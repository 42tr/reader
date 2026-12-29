"use strict";
const $ = (id) => document.getElementById(id),
  all = (s) => document.querySelectorAll(s);
const click = (id, f) => ($(id).onclick = f),
  label = (id, v) => ($(id).textContent = v);
const frame = $("appFrame"),
  body = $("novelBody"),
  prefs = storage("localStorage"),
  viewState = storage("sessionStorage");
function storage(name) {
  try {
    return window[name];
  } catch {
    // Some privacy policies deny access even to the Storage getter.
    return {
      getItem(k) {
        return this[k] ?? null;
      },
      setItem(k, value) {
        this[k] = value;
      },
      removeItem(k) {
        delete this[k];
      },
    };
  }
}
let works = [],
  root = "",
  work,
  screen,
  tab,
  filter = "all",
  desc = false,
  index = 0,
  page = 0;
let serial = 0,
  ready = false,
  saveTimer,
  scope,
  expiryTimer,
  deadline,
  clock = 0,
  lastTop = 0,
  dirty,
  toastTimer;
const inflight = new Set();
let pendingResume;
const reader = () => screen === "novel" || screen === "manga";
const desktop = () => frame.classList.toggle("mode-desktop", innerWidth >= 720);
desktop();
addEventListener("resize", desktop);
// Use touch capability rather than viewport width. Leave desktop wheel,
// keyboard and trackpad gestures to the browser.
if (matchMedia("(pointer: coarse)").matches) {
  document.documentElement.classList.add("touch-screen");
  document.querySelector('meta[name="viewport"]').content +=
    ", maximum-scale=1, user-scalable=no";
  // iOS can ignore viewport limits. Cancel only a second finger, never
  // single-finger scrolling, repeated taps, selection or trackpad gestures.
  document.addEventListener(
    "touchstart",
    (event) => {
      if (event.touches.length > 1) {
        tap = null;
        if (event.cancelable) event.preventDefault();
      }
    },
    { capture: true, passive: false },
  );
}
// Keep short phone landscapes compact without changing other screens.
const compactManga = matchMedia(
  "(width < 720px), (max-width: 1024px) and (max-height: 500px)",
);
function mangaToolbar() {
  const compact = compactManga.matches;
  $("screen-manga").querySelector("footer").hidden = compact;
  $("btnMangaToNovel").hidden = compact || !work?.novel.length;
  if (screen === "manga") header();
}
mangaToolbar();
compactManga.addEventListener("change", mangaToolbar);
function toast(t) {
  label("appToast", t);
  $("appToast").classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => $("appToast").classList.remove("show"), 2000);
}
function closePanels() {
  all(".popover,.drawer-backdrop").forEach((e) => e.classList.remove("open"));
}
function theme() {
  const t =
    screen === "novel" ? prefs.rtheme || "light" : prefs.theme || "light";
  for (const c of ["dark", "sepia"])
    frame.classList.toggle("theme-" + c, t === c);
  label("themeLabel", prefs.theme === "dark" ? "深色" : "浅色");
}
function show(s) {
  stopStream(s);
  clearTimeout(pollTimer);
  pendingResume = null;
  serial++;
  ready = false;
  closePanels();
  if (screen !== s) frame.classList.remove("hud-hidden");
  screen = s;
  if (s === "library") schedulePoll();
  theme();
  all(".screen").forEach((e) =>
    e.classList.toggle("active", e.id === "screen-" + s),
  );
  if (scope) viewState.view = JSON.stringify([s, work?.id, tab, scope]);
}
async function api(path, data, method = data ? "POST" : "GET", signal) {
  const r = await fetch("/api/" + path, {
    signal,
    method,
    headers: data ? { "Content-Type": "application/json" } : {},
    body: JSON.stringify(data),
    keepalive: method === "PUT",
  });
  if (r.status === 401 && path !== "login") {
    if (scope) lock();
    else {
      viewState.removeItem("view");
      show("login");
    }
    throw Error("请解锁书库");
  }
  if (path.startsWith("source") && !r.ok)
    throw Error(r.status === 409 ? (path === "sources" ? "书源已存在或正在同步，请检查书源列表" : "正在同步，请稍后再试") : "请核对授权地址、分支与目录");
  if (r.status === 400)
    throw Object.assign(Error("索引已更新，请重新扫描"), { status: 400 });
  if (!r.ok)
    throw Error(
      path === "login" && r.status === 401
        ? "密码错误"
        : "操作失败，请重试或重新扫描",
    );
  if (r.status !== 204 && r.status !== 202)
    return r.headers.get("content-type").includes("json") ? r.json() : r.text();
}
addEventListener("unhandledrejection", (e) => {
  e.preventDefault();
  toast(e.reason.message);
});
$("login").onsubmit = async (e) => {
  e.preventDefault();
  $("btnLogin").disabled = true;
  try {
    await api("login", {
      password: $("u-pass").value,
      remember: $("remember").checked,
    });
    lockChannel.postMessage("lock");
    await load(false);
  } finally {
    $("btnLogin").disabled = false;
    $("u-pass").value = "";
  }
};
const lockChannel = new BroadcastChannel("jingyue-lock");
function pendingKeys() {
  return Object.keys(prefs).filter((k) =>
    k.startsWith("jy.pending." + scope + "."),
  );
}
function lock() {
  images?.close();
  images = null;
  stopStream();
  clearTimeout(pollTimer);
  pendingResume = null;
  frame.style.visibility = "hidden";
  ready = false;
  serial++;
  clearTimeout(saveTimer);
  clearTimeout(expiryTimer);
  pendingKeys().forEach((k) => prefs.removeItem(k));
  scope = null;
  viewState.removeItem("view");
  location.replace("/");
}
lockChannel.onmessage = () => lock();
click("btnLogout", async () => {
  pendingResume = null;
  await Promise.all(inflight);
  await api("logout", {});
  lockChannel.postMessage("lock");
  lock();
});
async function verify() {
  const me = await api("me");
  if (scope && me.scope !== scope) {
    lock();
    throw Error("会话已更换");
  }
  scope = me.scope;
  if (document.hidden) frame.style.visibility = "hidden";
  clock = Math.max(clock, me.seq);
  deadline = Date.now() + (me.expiry - me.now) * 1000;
  images ??= imageCache(scope, me.imageKey);
  clearTimeout(expiryTimer);
  function expire() {
    const left = deadline - Date.now();
    if (left <= 0) lock();
    else expiryTimer = setTimeout(expire, Math.min(left, 2147483647));
  }
  expire();
}
async function load(restore) {
  await verify();
  // Only unacknowledged writes for this server session and library can be replayed.
  await Promise.all(pendingKeys().map((k) => send(k)));
  const data = await api("works");
  version = data.version;
  works = data.works;
  root = data.root;
  document.querySelector("#libPopover .pop-meta").textContent =
    "书库根目录 " + root;
  if (location.hash === "#cast") {
    history.replaceState(null, "", location.pathname + location.search);
    work = works.find((book) => book.has_cast);
    if (work) {
      detail();
      $("castEntry").click();
      return;
    }
    return shelf();
  }
  if (restore && viewState.view) {
    const [s, id, t, owner] = JSON.parse(viewState.view);
    work = owner === scope && works.find((w) => w.id === id);
    if (work) {
      if (["novel", "manga"].includes(s) && work[s].length)
        return read(s, undefined, undefined, true);
      if (s === "detail") return detail(t);
    }
  }
  shelf();
}
let version,
  pollTimer,
  polling = false;
function visibleShelf() {
  return scope && !document.hidden && screen === "library";
}
function schedulePoll(delay = 5000) {
  clearTimeout(pollTimer);
  if (visibleShelf()) pollTimer = setTimeout(syncShelf, delay);
}
async function syncShelf() {
  if (!visibleShelf() || polling || pendingResume) {
    schedulePoll();
    return;
  }
  polling = true;
  const ticket = serial;
  const relevant = () => visibleShelf() && ticket === serial && !pendingResume;
  try {
    if ((await api("version")) === version || !relevant()) return;
    await Promise.all(inflight);
    if (!relevant()) return;
    const data = await api("works");
    if (!relevant()) return;
    const scroller = document.querySelector(".lib-scroll"),
      offset = scroller.scrollTop;
    works = data.works;
    version = data.version;
    render();
    scroller.scrollTop = offset;
  } catch {
    /* A transient network failure keeps the last good shelf. */
  } finally {
    polling = false;
    schedulePoll();
  }
}
function shelf() {
  show("library");
  schedulePoll(0);
  render();
}
function el(tag, cls, text) {
  const e = document.createElement(tag);
  e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}
const base = (w) => "/api/works/" + w.id;
function cover(node, w) {
  node.textContent = w.title.slice(0, 2);
  if (w.cover) {
    const img = new Image();
    img.loading = "lazy";
    img.alt = w.title;
    img.src = base(w) + "/cover";
    img.onerror = () => (node.textContent = w.title.slice(0, 2));
    node.replaceChildren(img);
  }
}
function badges(node, w) {
  node.replaceChildren();
  if (w.novel.length)
    node.append(el("span", "badge novel", "TXT " + w.novel.length + "章"));
  if (w.manga.length)
    node.append(el("span", "badge manga", "漫画 " + w.manga.length + "话"));
}
function render() {
  pendingResume = null;
  const q = $("searchInput").value.trim().toLowerCase();
  document.querySelector("[data-filter=all]").textContent =
    "全部 (" + works.length + ")";
  const list = $("workList");
  list.replaceChildren();
  for (const w of works) {
    if (![w.title, w.author].some((s) => s.toLowerCase().includes(q))) continue;
    if (
      (filter === "reading" && !w.last) ||
      (filter === "both" && !(w.novel.length && w.manga.length)) ||
      (["manga", "novel"].includes(filter) && !w[filter].length)
    )
      continue;
    const card = el("div", "work-card"),
      c = el("div", "work-cover"),
      info = el("div", "work-info"),
      line = el("div", "work-title-row"),
      b = el("div", "work-badges"),
      btn = el("button", "quick-resume", "续读");
    cover(c, w);
    badges(b, w);
    if (w.visited.length < w.novel.length + w.manga.length)
      line.append(el("span", "unread-dot"));
    line.append(el("span", "work-title", w.title));
    const p = w.positions?.[w.last];
    const last = p
      ? w[w.last][p.index].title +
        " · " +
        (w.last === "novel"
          ? Math.round(p.ratio * 100) + "%"
          : "第 " + (p.page + 1) + " 页")
      : "尚未阅读";
    info.append(line, b, el("div", "work-progress", last));
    card.append(c, info, btn);
    card.tabIndex = 0;
    card.setAttribute("role", "link");
    card.onclick = () => {
      work = w;
      detail(w.last);
    };
    card.onkeydown = (e) => {
      if (e.target === card && e.key === "Enter") card.click();
    };
    btn.onclick = (e) => {
      e.stopPropagation();
      resume(w);
    };
    list.append(card);
  }
  if (!list.childElementCount)
    list.append(
      el(
        "p",
        "pop-meta",
        works.length ? "没有找到匹配的作品" : "书库为空，添加作品后请重新扫描",
      ),
    );
}
for (const b of all("[data-filter]"))
  b.onclick = () => {
    filter = b.dataset.filter;
    all("[data-filter]").forEach((x) => x.classList.toggle("active", x === b));
    render();
  };
click("btnToggleSearch", () => {
  if ($("searchBarWrap").classList.toggle("open")) $("searchInput").focus();
  else {
    $("searchInput").value = "";
    render();
  }
});
$("searchInput").oninput = render;
click("btnRescan", async () => {
  pendingResume = null;
  closePanels();
  await Promise.all(inflight);
  const ticket = serial;
  const n = await api("rescan", {});
  if (ticket !== serial) return;
  await syncShelf();
  toast("扫描完成，共 " + n + " 部作品");
});
click("btnToggleTheme", () => {
  prefs.theme = prefs.theme === "dark" ? "light" : "dark";
  theme();
});
function detail(mode, selected = false) {
  const w = work;
  tab = w[mode]?.length ? mode : w.novel.length ? "novel" : "manga";
  show("detail");
  $("castEntry").hidden = !w.has_cast;
  label("detailTopTitle", w.title);
  label("detailName", w.title);
  label("detailSummary", w.summary);
  $("detailSummary").hidden = !w.summary;
  label("detailAuthor", [w.author, ...w.tags].filter(Boolean).join(" · "));
  label("detailFolderPath", "目录 " + root + "/" + w.folder);
  cover($("detailCover"), w);
  badges($("detailBadges"), w);
  for (const b of all("[data-tab]")) {
    const m = b.dataset.tab,
      n = w[m].length;
    b.textContent = (m === "novel" ? "小说" : "漫画") + " (" + n + ")";
    b.disabled = !n;
    b.classList.toggle("active", m === tab);
    b.onclick = () => detail(m, true);
  }
  // An explicit tab choice targets that format. Otherwise resume the latest
  // position across devices, even if the shelf was already open.
  $("detailResumeBtn").onclick = () => resume(w, selected ? tab : undefined);
  label("chapterGroupLabel", tab === "novel" ? "小说目录 · TXT" : "漫画目录");
  $("chapterList").classList.toggle("manga-grid", tab === "manga");
  rows("chapterList");
}
function rows(id) {
  const list = $(id);
  list.replaceChildren();
  const visited = new Set(work.visited);
  const nodes = work[tab].map((it, i) => {
    const current = work.positions?.[tab]?.index === i;
    const state = current ? "current" : visited.has(it.key) ? "read" : "unread";
    const row = el("button", "chapter-row " + state),
      left = el("span", "ch-left");
    if (state === "unread") left.append(el("span", "unread-dot"));
    left.append(el("span", "ch-name", it.title));
    row.append(
      left,
      el(
        "span",
        "ch-meta",
        current
          ? "在读"
          : state === "read"
            ? "已读"
            : tab === "novel"
              ? "未读"
              : it.files.length + " 页",
      ),
    );
    row.onclick = () => read(tab, i);
    return row;
  });
  list.append(...(desc ? nodes.reverse() : nodes));
}
click("btnSortChapters", () => {
  desc = !desc;
  label("sortLabel", desc ? "倒序" : "正序");
  rows("chapterList");
  closePanels();
});
// A shelf card or detail page can predate another device's latest write.
async function resume(source, target) {
  if (
    !scope ||
    (pendingResume?.id === source.id && pendingResume.target === target)
  )
    return;
  flush();
  const request = { id: source.id, target };
  pendingResume = request;
  const current = () => pendingResume === request && scope;
  try {
    // Reserve the time of the click, not the time a delayed response arrives.
    const action = nextSequence();
    await Promise.all(inflight);
    if (!current()) return;
    const outstanding = () =>
      pendingKeys().filter(
        (k) => JSON.parse(prefs.getItem(k))?.id === source.id,
      );
    await Promise.all(outstanding().map(send));
    if (!current()) return;
    if (outstanding().length) throw Error();
    const latest = await api("works/" + source.id);
    if (!current()) return;
    const mode =
      target || latest.last || (latest.novel.length ? "novel" : "manga");
    if (latest.id !== source.id || !latest[mode]?.length) throw Error();
    works = works.map((w) => (w.id === latest.id ? latest : w));
    work = latest;
    // Opening an existing position is read-only. Only first visits and
    // explicit changes of mode need to record a new last mode.
    await read(mode, undefined, undefined, latest.last === mode, action);
  } catch {
    if (current()) toast("无法同步最新进度，请稍后重试");
  } finally {
    if (current()) pendingResume = null;
  }
}
all("[data-back]").forEach(
  (b) =>
    (b.onclick = () => {
      flush();
      if (b.dataset.back === "library") shelf();
      else detail(tab);
    }),
);
function send(k) {
  const raw = prefs.getItem(k);
  if (!raw) return;
  const task = api("progress", JSON.parse(raw), "PUT")
    .then(() => prefs.removeItem(k))
    .catch((e) => {
      if (e.status === 400) prefs.removeItem(k);
      toast("进度保存失败");
    })
    .finally(() => inflight.delete(task));
  inflight.add(task);
  return task;
}
// Allocate at the reader action, before any asynchronous chapter fetch.
function nextSequence() {
  const seq = Math.max(
    clock + 1,
    Number(prefs["jy.clock"] || 0) + 1,
    Math.floor((performance.timeOrigin + performance.now()) * 1000),
  );
  prefs["jy.clock"] = clock = seq;
  return seq;
}
function save(defer = false, seq = nextSequence(), savedRatio) {
  pendingResume = null;
  clearTimeout(saveTimer);
  if (!ready || !reader() || !scope) return;
  const it = work[screen][index],
    r = screen === "novel" ? (savedRatio ?? ratio()) : 0;
  const data = {
    id: work.id,
    mode: screen,
    index,
    page,
    ratio: r,
    key: it.key,
    page_key: it.pages?.[page] ?? it.key,
    seq,
    scope,
  };
  work.last = screen;
  (work.positions ??= {})[screen] = { index, page, ratio: r };
  if (!work.visited.includes(it.key)) work.visited.push(it.key);
  const k = "jy.pending." + scope + "." + seq;
  prefs.setItem(k, JSON.stringify(data));
  if (dirty) prefs.removeItem(dirty);
  dirty = k;
  if (defer) saveTimer = setTimeout(commit, 180);
  else commit();
}
function commit() {
  clearTimeout(saveTimer);
  if (dirty) {
    send(dirty);
    dirty = null;
  }
}
function flush() {
  changed();
  commit();
}
body.onscroll = changed;
function conceal() {
  if (stream?.ahead) {
    stream.run = null;
    images?.cancelExcept(new Set([imageSource(stream.active.coord).id]));
  }
  clearTimeout(pollTimer);
  pendingResume = null;
  if (!scope) return;
  frame.style.visibility = "hidden";
  flush();
}
async function wake() {
  if (!scope || document.hidden) return;
  if (Date.now() >= deadline) {
    lock();
    return;
  }
  try {
    await verify();
    if (scope && !document.hidden) {
      frame.style.visibility = "";
      if (stream?.ahead) pump(stream);
      schedulePoll(0);
    }
  } catch {
    if (scope) lock();
  }
}
addEventListener("pagehide", conceal);
document.addEventListener("visibilitychange", () =>
  document.hidden ? conceal() : wake(),
);
addEventListener("pageshow", (e) => {
  if (e.persisted) location.reload();
});
addEventListener("focus", () => {
  if (scope && Date.now() >= deadline) lock();
});
function settings() {
  $("novelArticle").style.fontSize = (prefs.size || 16) + "px";
  $("novelArticle").style.lineHeight = prefs.lh || "1.9";
  for (const [k, v] of Object.entries({
    rtheme: "light",
    lh: "1.9",
  }))
    all("[data-" + k + "]").forEach((b) =>
      b.classList.toggle("active", b.dataset[k] === (prefs[k] || v)),
    );
  theme();
}
function layout(f) {
  const r = ratio();
  f();
  settings();
  if (stream) {
    windowAround(stream);
    align(stream, r);
    pump(stream);
  }
}
for (const b of all("[data-rtheme],[data-lh]"))
  b.onclick = () => layout(() => Object.assign(prefs, b.dataset));
click("fontPlus", () =>
  layout(() => (prefs.size = Math.min(30, Number(prefs.size || 16) + 1))),
);
click("fontMinus", () =>
  layout(() => (prefs.size = Math.max(13, Number(prefs.size || 16) - 1))),
);
// Persist only encrypted compressed bytes. A reload must obtain the key from
// authenticated /me again. IndexedDB failures never prevent online reading.
const diskPages = 1024,
  diskBytes = 512 * 1024 * 1024,
  recordOverhead = 12 + 16; // AES-GCM nonce and authentication tag
async function openImageStore(
  secret,
  maxEntries = diskPages,
  maxBytes = diskBytes,
) {
  if (!secret || !crypto.subtle) return null;
  const key = await crypto.subtle.importKey(
    "raw",
    Uint8Array.from(secret.match(/../g), (s) => parseInt(s, 16)),
    "AES-GCM",
    false,
    ["encrypt", "decrypt"],
  );
  const db = await new Promise((resolve, reject) => {
    const req = indexedDB.open("jy-images", 2);
    req.onupgradeneeded = () => {
      const db = req.result;
      // Older disposable entries have no byte accounting.
      if (db.objectStoreNames.contains("images"))
        db.deleteObjectStore("images");
      db.createObjectStore("images");
      db.createObjectStore("metadata");
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = req.onblocked = reject;
  });
  db.onversionchange = () => db.close();
  // Serialize accounting across tabs. Only the bounded list of IDs and sizes
  // is read on writes; reading an image fetches that one record only.
  function update(id, record, keep) {
    const tx = db.transaction(["images", "metadata"], "readwrite");
    const images = tx.objectStore("images");
    const metadata = tx.objectStore("metadata");
    const req = metadata.get("order");
    req.onsuccess = () => {
      const order = (req.result || []).filter((entry) => entry.id !== id);
      if (record) {
        images.put(record, id);
        order.push({ id, size: record.iv.byteLength + record.data.byteLength });
      } else images.delete(id);
      let bytes = order.reduce((total, entry) => total + entry.size, 0);
      while (order.length > maxEntries || bytes > maxBytes) {
        // Prefer old works and pages behind us over unread pages.
        const outside = order.findIndex((entry) => !keep?.has(entry.id));
        const [oldest] = order.splice(Math.max(0, outside), 1);
        bytes -= oldest.size;
        images.delete(oldest.id);
      }
      metadata.put(order, "order");
    };
    return new Promise((resolve, reject) => {
      tx.oncomplete = resolve;
      tx.onabort = reject;
    });
  }
  const params = (id, iv, type) => ({
    name: "AES-GCM",
    iv,
    additionalData: new TextEncoder().encode(id + "/" + type),
  });
  return {
    async sizes() {
      return new Promise((resolve, reject) => {
        const req = db
          .transaction("metadata")
          .objectStore("metadata")
          .get("order");
        req.onerror = reject;
        req.onsuccess = () =>
          resolve(new Map((req.result || []).map((e) => [e.id, e.size])));
      });
    },
    async get(id) {
      const record = await new Promise((resolve, reject) => {
        const req = db.transaction("images").objectStore("images").get(id);
        req.onerror = reject;
        req.onsuccess = () => resolve(req.result);
      });
      if (!record) return;
      const bytes = await crypto.subtle.decrypt(
        params(id, record.iv, record.type),
        key,
        record.data,
      );
      return new Blob([bytes], { type: record.type });
    },
    async put(id, blob, keep) {
      if (blob.size > 64 * 1024 * 1024 || blob.size + recordOverhead > maxBytes)
        return;
      const iv = crypto.getRandomValues(new Uint8Array(12));
      const data = await crypto.subtle.encrypt(
        params(id, iv, blob.type),
        key,
        await blob.arrayBuffer(),
      );
      return update(id, { type: blob.type, iv, data }, keep);
    },
    remove(id) {
      return update(id);
    },
    clear() {
      const tx = db.transaction(["images", "metadata"], "readwrite");
      tx.objectStore("images").clear();
      tx.objectStore("metadata").clear();
    },
  };
}

function imageCache(owner, secret) {
  const memory = new Map(),
    pending = new Map();
  const downloaded = new WeakSet();
  let persistent = false,
    protectedPages;
  const disk = openImageStore(secret)
    .then((store) => {
      persistent = !!store;
      return store;
    })
    .catch(() => null);
  let size = 0,
    closed = false;
  function check() {
    if (closed || scope !== owner || Date.now() >= deadline) throw Error();
  }
  function drop(id) {
    size -= memory.get(id)?.size || 0;
    memory.delete(id);
  }
  async function load(id, url, signal, ahead) {
    // A stalled database (e.g. a blocked upgrade) must not stall the reader.
    let timer;
    const cached = await Promise.race([
      disk.then((s) => s?.get(id)).catch(() => null),
      new Promise((resolve) => (timer = setTimeout(resolve, 500))),
    ]);
    clearTimeout(timer);
    check();
    if (cached) return cached;
    const response = await fetch(url, {
      signal,
      cache: "no-store",
      priority: ahead ? "low" : "high",
    });
    if (response.status === 401 && !closed) lock();
    if (!response.ok) throw Error();
    const blob = await response.blob();
    check();
    downloaded.add(blob);
    return blob;
  }
  return {
    get persistent() {
      return persistent;
    },
    async sizes() {
      if (!persistent) return;
      try {
        return await (await disk).sizes();
      } catch {
        persistent = false;
      }
    },
    cancelExcept(keep) {
      protectedPages = keep;
      for (const [id, request] of pending) {
        if (!keep?.has(id)) {
          pending.delete(id);
          request.controller.abort();
        }
      }
    },
    async get(id, url, ahead = false) {
      check();
      if (memory.has(id)) {
        const blob = memory.get(id);
        memory.delete(id);
        memory.set(id, blob);
        return blob;
      }
      if (!pending.has(id)) {
        // Allow quick backtracking to rejoin an outstanding request without
        // letting abandoned prefetches accumulate on slow connections.
        if (pending.size >= 6) {
          const oldest = pending.keys().next().value;
          pending.get(oldest).controller.abort();
          pending.delete(oldest);
        }
        const controller = new AbortController();
        const task = load(id, url, controller.signal, ahead)
          .then((blob) => {
            check();
            controller.signal.throwIfAborted();
            if (blob.size <= 12 * 1024 * 1024) {
              memory.set(id, blob);
              size += blob.size;
              while (size > 12 * 1024 * 1024 || memory.size > 24)
                drop(memory.keys().next().value);
            }
            return blob;
          })
          .finally(() => {
            if (pending.get(id)?.controller === controller) pending.delete(id);
          });
        pending.set(id, { controller, task });
      }
      const blob = await pending.get(id).task;
      check();
      return blob;
    },
    async persist(id, blob) {
      if (closed || !downloaded.delete(blob)) return;
      try {
        await (await disk)?.put(id, blob, protectedPages);
      } catch {
        persistent = false;
      }
    },
    failed(id) {
      drop(id);
      disk.then((s) => s?.remove(id)).catch(() => {});
    },
    close() {
      closed = true;
      memory.clear();
      for (const { controller } of pending.values()) controller.abort();
      disk.then((s) => s?.clear()).catch(() => {});
    },
  };
}
let images;

// Keep only the active item, its predecessor and a bounded forward window.
// The previous placeholder makes an upward gesture possible even after a direct jump.
const stage = $("mangaStage");
// The reader restores its own page inside a replaceable scroll container.
if ("scrollRestoration" in history) history.scrollRestoration = "manual";
let stream;
function stopStream(nextScreen) {
  if (!stream) return;
  if (stream.ahead && nextScreen !== "manga") images?.cancelExcept();
  stream.observer.disconnect();
  for (const node of [...stream.list.children]) discard(node);
  stream.list.replaceChildren();
  stream.list.style.removeProperty("padding-top");
  stream = null;
}
function discard(node) {
  node.controller?.abort();
  const img = node.querySelector("img");
  if (img) {
    img.onload = img.onerror = null;
    img.removeAttribute("src");
  }
  node.remove();
}
function neighbor(i, j, d) {
  if (screen === "novel") return work.novel[i + d] ? [i + d, 0] : null;
  j += d;
  if (j < 0) {
    if (!i) return null;
    j = work.manga[--i].files.length - 1;
  } else if (j >= work.manga[i].files.length) {
    if (!work.manga[++i]) return null;
    j = 0;
  }
  return [i, j];
}
function adjacent(d) {
  return neighbor(index, page, d);
}
function header() {
  const it = work[screen][index];
  const title = innerWidth < 480 ? it.title : work.title + " · " + it.title;
  if (screen === "novel") {
    label("novelHeaderTitle", title);
    document.querySelector("#novelSettingsPop .pop-meta").textContent =
      "来源 " + it.files[0];
    label("novelProgress", index + 1 + " / " + work.novel.length + " 章");
    $("btnPrevNovel").disabled = !index;
    $("btnNextNovel").disabled = index === work.novel.length - 1;
  } else {
    label("mangaHeaderTitle", compactManga.matches ? it.title : title);
    label(
      "mangaProgress",
      "第 " + (page + 1) + " / " + it.files.length + " 页",
    );
    $("mangaLtrFill").style.width = ((page + 1) / it.files.length) * 100 + "%";
    $("btnMangaNext").disabled = !adjacent(1);
    $("btnMangaPrev").disabled = !adjacent(-1);
  }
}
function span(s) {
  const h = s.active.offsetHeight;
  return Math.max(1, adjacent(1) ? h : h - s.box.clientHeight);
}
function ratio() {
  if (!stream) return 0;
  return Math.max(
    0,
    Math.min(
      1,
      (stream.box.scrollTop - stream.active.offsetTop) / span(stream),
    ),
  );
}
function align(s, r = 0) {
  if (s !== stream) return;
  s.box.scrollTop = s.active.offsetTop + r * span(s);
  lastTop = s.box.scrollTop;
  s.fraction = r;
}
function mark(s, node) {
  s.active?.style.removeProperty("min-height");
  s.active?.classList.remove("reading");
  s.active = node;
  node.classList.add("reading");
  [index, page] = node.coord;
  if (screen === "novel") {
    $("novelChTitle")?.removeAttribute("id");
    $("novelText")?.removeAttribute("id");
    const h = node.querySelector("h1"),
      text = node.querySelector(".chapter-text");
    if (h) h.id = "novelChTitle";
    if (text) text.id = "novelText";
  }
  header();
}
function leaf(c) {
  const n = el("section", "leaf waiting");
  n.coord = c;
  if (screen === "manga") {
    if (!neighbor(...c, 1)) n.dataset.bookEnd = "";
    if (work.manga[c[0]].files.length === 1) n.dataset.single = "";
    n.append(el("div", "page-placeholder", `第 ${c[1] + 1} 页`));
  } else n.textContent = "加载中…";
  return n;
}
// Keep the scroll coordinate system fixed as images leave the DOM. Only
// numbers and page coordinates survive eviction, never nodes or image data.
function rememberBefore(s, target) {
  const past = s.past;
  if (target === s.active.previousElementSibling) {
    past.pop();
    return;
  }
  for (let n = s.active; n !== target; n = n.nextElementSibling) {
    past.push({
      coord: n.coord,
      top: n.offsetTop,
      height: n.nextElementSibling.offsetTop - n.offsetTop,
    });
  }
}
function reserve(node, height) {
  node.style.setProperty("--reserved", height + "px");
}
const maxMangaLeaves = 14;
function windowAround(s) {
  const prev = adjacent(-1),
    next = adjacent(1);
  const after = next && next[0] === index ? neighbor(...next, 1) : null;
  const ahead = [next, after].filter(Boolean);
  // Keep already decoded short strips that still fill the viewport.
  if (s.ahead && ahead.length) {
    let n = s.active;
    while (n.nextElementSibling) {
      n = n.nextElementSibling;
      if (ahead.some((c) => String(c) === String(n.coord))) continue;
      if (
        ahead.length >= maxMangaLeaves - 2 ||
        n.coord[0] > index + 1 ||
        String(neighbor(...ahead.at(-1), 1)) !== String(n.coord) ||
        n.offsetTop >= s.box.scrollTop + s.box.clientHeight
      )
        break;
      ahead.push(n.coord);
    }
  }
  // Commit the increased padding first. WebKit can otherwise clamp to
  // a temporary bottom as the old image is detached at an episode end.
  const top = s.past.at(-1)?.top || 0;
  if (top > (parseFloat(s.list.style.paddingTop) || 0)) {
    s.list.style.paddingTop = top + "px";
    void s.list.offsetHeight;
  }
  const wanted = [prev, [index, page], ...ahead].filter(Boolean);
  for (const n of [...s.list.children]) {
    if (!wanted.some((c) => String(c) === String(n.coord))) discard(n);
  }
  for (const [i, c] of wanted.entries()) {
    const at = s.list.children[i];
    if (String(at?.coord) !== String(c))
      s.list.insertBefore(leaf(c), at || null);
  }
  if (s.ahead && prev) {
    const n = s.active.previousElementSibling;
    // A direct open has no measurements yet. Freeze its one predecessor
    // instead of sizing it again whenever the toolbar changes height.
    if (!s.past.length)
      s.past.push({ coord: prev, top: 0, height: n.offsetHeight });
    const slot = s.past.at(-1);
    reserve(n, slot.height);
    s.list.style.paddingTop = slot.top + "px";
  } else if (s.ahead) s.list.style.paddingTop = "";
}
// A short strip may need more than two successors to fill the screen.
function extendManga(s) {
  const tail = s.list.lastElementChild;
  if (!tail.loaded || s.list.childElementCount >= maxMangaLeaves) return false;
  const next = neighbor(...tail.coord, 1);
  if (
    !next ||
    next[0] > index + 1 ||
    tail.offsetTop + tail.querySelector("img").offsetHeight >=
      s.box.scrollTop + s.box.clientHeight
  )
    return false;
  s.list.append(leaf(next));
  return true;
}
function imageSource([i, j]) {
  const it = work.manga[i];
  return {
    id: [scope, it.pages[j], it.image_versions?.[j] ?? version].join("/"),
    url:
      base(work) +
      "/manga/" +
      i +
      "/" +
      j +
      "?key=" +
      it.key +
      "&page_key=" +
      it.pages[j] +
      (it.image_versions?.[j] ? "&v=" + it.image_versions[j] : ""),
  };
}
async function fill(s, node) {
  if (!node || node.loaded || node.failed || s !== stream) return;
  if (node.loading) return node.loading;
  const [i, j] = node.coord,
    it = work[screen][i];
  const valid = () => s === stream && node.isConnected;
  // Scroll events may still be queued when the response arrives. Resolve
  // the visible leaf before changing placeholder geometry or saving progress.
  const reconcile = () => {
    if (!valid()) return false;
    changed();
    return valid();
  };
  node.loading = (async () => {
    try {
      let seam;
      if (screen === "novel") {
        node.controller = new AbortController();
        const text = await api(
          "works/" + work.id + "/novel/" + i + "?key=" + it.key,
          undefined,
          "GET",
          node.controller.signal,
        );
        if (!reconcile()) return;
        const lines = text
          .split("\n")
          .map((x) => x.trim())
          .filter(Boolean);
        if (lines[0] === it.title) lines.shift();
        const content = el("div", "chapter-text");
        for (const line of lines) content.append(el("p", "", line));
        node.replaceChildren(el("h1", "novel-ch-title", it.title), content);
      } else {
        const cache = images;
        const { id, url } = imageSource(node.coord);
        if (s.ahead.get(id) === -1) throw Error();
        const img = new Image();
        img.draggable = false;
        img.alt = it.title + " 第 " + (j + 1) + " 页";
        img.dataset.source = url;
        const blob = await cache.get(id, url, node !== s.active);
        if (!valid()) return;
        node.bytes = blob.size;
        const src = URL.createObjectURL(blob);
        try {
          img.src = src;
          node.append(img);
          await img.decode();
          cache.persist(id, blob);
        } catch (error) {
          if (valid()) cache.failed(id);
          throw error;
        } finally {
          URL.revokeObjectURL(src);
        }
        if (!reconcile()) return;
        // A late response above the viewport must not resize its slot.
        // It can be decoded again from cache when the reader returns.
        if (node === s.active.previousElementSibling) {
          img.remove();
          node.loading = null;
          return;
        }
        // Only a cold backward entry can have an estimated predecessor
        // height. Keep the distance to the seam when that estimate resolves.
        if (node.backward) seam = node.nextElementSibling?.offsetTop;
        node.querySelector(".page-placeholder").remove();
      }
      node.loaded = true;
      node.classList.remove("waiting");
      if (s.ahead) {
        if (seam && node === s.active) {
          const delta = node.nextElementSibling.offsetTop - seam;
          if (Math.abs(delta) > 1)
            stage.scrollTop = Math.max(node.offsetTop, stage.scrollTop + delta);
        }
        extendManga(s);
        if (node === s.active) {
          // The revealed image can be shorter than its placeholder.
          mangaChanged(s);
          if (node === s.active && !ready) {
            ready = true;
            if (s.action) save(false, s.action);
          }
        }
        return;
      }
      if (node === s.active.previousElementSibling) align(s, s.fraction);
      if (node === s.active) {
        mark(s, node);
        // A placeholder's height is unrelated to the chapter or image height.
        // Preserve the user's pixel offset, except on a saved-ratio restore.
        const r =
          s.pendingOffset == null
            ? s.fraction
            : Math.min(s.pendingOffset, Math.max(0, span(s) - 2)) / span(s);
        s.pendingOffset = null;
        align(s, r);
        if (!ready) {
          ready = true;
          if (s.action) save(false, s.action, s.fraction);
        }
      }
    } catch (error) {
      if (!reconcile()) return;
      if (s.ahead && error.name === "AbortError") {
        node.loading = null;
        return;
      }
      const placeholder = node.querySelector(".page-placeholder");
      if (placeholder) node.querySelector("img")?.remove();
      node.failed = true;
      node.className = "leaf failed" + (node === s.active ? " reading" : "");
      const retry = el("button", "nav-step-btn", "加载失败，点此重试");
      retry.onclick = (e) => {
        e.stopPropagation();
        if (!valid()) return;
        node.failed = false;
        node.loading = null;
        node.classList.remove("failed");
        node.classList.add("waiting");
        if (s.ahead) {
          s.ahead.delete(imageSource(node.coord).id);
          s.run = null;
        }
        if (placeholder) retry.remove();
        else node.textContent = "加载中…";
        pump(s);
      };
      if (placeholder) placeholder.append(retry);
      else node.replaceChildren(retry);
      if (!s.ahead) api("me").catch(() => {});
    }
  })();
  return node.loading;
}
// Only the small DOM window is decoded. Keep a moving ledger of byte sizes
// (or -1 for failures) so scrolling never restarts a completed download pass.
async function mangaPump(s) {
  if (
    document.hidden ||
    frame.style.visibility === "hidden" ||
    s.run?.active === s.active
  )
    return;
  const run = (s.run = { active: s.active });
  const current = () =>
    s === stream &&
    s.run === run &&
    !document.hidden &&
    scope &&
    Date.now() < deadline;
  const cache = images;
  const plan = [];
  let coord = s.active.coord;
  while (coord && coord[0] <= index + 1 && plan.length < diskPages) {
    plan.push(imageSource(coord));
    coord = neighbor(...coord, 1);
  }
  const wanted = new Set(plan.map((p) => p.id));
  const previous = s.active.previousElementSibling;
  if (previous) wanted.add(imageSource(previous.coord).id);
  cache.cancelExcept(wanted);
  for (const id of s.ahead.keys()) if (!wanted.has(id)) s.ahead.delete(id);
  let bytes = 0,
    node = s.active;
  for (const [distance, { id, url }] of plan.entries()) {
    if (!current()) return;
    if (node) {
      await fill(s, node);
      if (!current()) return;
      bytes += (node.bytes || 0) + recordOverhead;
      node = node.nextElementSibling;
      continue;
    }
    if (
      bytes >= diskBytes ||
      (!cache.persistent && (distance > 8 || bytes >= 6 * 1024 * 1024))
    )
      break;
    // On a revisit, skip stored pages without decrypting the whole episode.
    // Visible leaves always read and authenticate the actual record.
    if (!s.ahead.has(id) && s.snapshotEpisode !== index) {
      const sizes = await cache.sizes();
      if (!current()) return;
      s.snapshotEpisode = index;
      for (const [key, size] of sizes || []) {
        if (wanted.has(key) && !s.ahead.has(key))
          s.ahead.set(key, size - recordOverhead);
      }
    }
    if (!s.ahead.has(id)) {
      try {
        const blob = await cache.get(id, url, true);
        if (!current()) return;
        s.ahead.set(id, blob.size);
        if (bytes + blob.size + recordOverhead > diskBytes) break;
        await cache.persist(id, blob);
      } catch (error) {
        if (!current() || error.name === "AbortError") return;
        s.ahead.set(id, -1);
      }
    }
    const size = s.ahead.get(id);
    if (size >= 0) bytes += size + recordOverhead;
  }
}
async function pump(s) {
  if (s.ahead) return mangaPump(s);
  const active = s.active;
  for (
    let n = active;
    n && s === stream && s.active === active;
    n = n.nextElementSibling
  ) {
    if (
      n !== active &&
      n.previousElementSibling !== active &&
      n.offsetTop - s.box.scrollTop > 2 * s.box.clientHeight
    )
      break;
    await fill(s, n);
    if (!n.loaded) return;
  }
}
function moveTo(s, node, jump) {
  const offset = jump ? 0 : Math.max(0, s.box.scrollTop - node.offsetTop);
  commit();
  const oldTop = node.offsetTop;
  if (s.ahead) {
    node.backward = !jump && node === s.active.previousElementSibling;
    rememberBefore(s, node);
  }
  mark(s, node);
  windowAround(s);
  s.pendingOffset = node.loaded ? null : offset;
  const r = Math.min(1, offset / span(s));
  // Only a jump or extending past the start of a resumed window needs
  // positioning. Ordinary forward and reverse scrolls remain native.
  if (!s.ahead || jump || (node.backward && node.offsetTop > oldTop + 1))
    align(s, r);
  else s.fraction = r;
  s.action = nextSequence();
  ready = !!node.loaded || (jump && screen === "manga");
  if (ready) save(false, s.action, r);
  // A fling across several short images may leave an already decoded
  // tail. In that case there is no pending load to extend the window.
  if (s.ahead) extendManga(s);
  pump(s);
}
function mangaChanged(s) {
  // Rubber-band overscroll is not additional reading distance.
  const bottom = stage.scrollHeight - stage.clientHeight;
  lastTop = Math.max(0, Math.min(stage.scrollTop, bottom));
  let n = [...s.list.children].findLast((n) => n.offsetTop <= lastTop);
  // A short final image cannot reach the top without adding blank space.
  const tail = s.list.lastElementChild;
  if (
    compactManga.matches &&
    bottom > 0 &&
    lastTop === bottom &&
    n === tail.previousElementSibling &&
    tail.loaded &&
    tail.hasAttribute("data-book-end")
  )
    n = tail;
  if (!n) {
    // A fast reverse fling can land inside the accumulated padding.
    const i = s.past.findLastIndex((slot) => slot.top <= lastTop);
    const slot = s.past[i];
    if (!slot) return;
    n = leaf(slot.coord);
    reserve(n, slot.height);
    s.past.length = i + 1;
    s.list.style.paddingTop = slot.top + "px";
    s.list.prepend(n);
    // Reuse the ordinary backward transition even across several pages.
    while (s.active.previousElementSibling !== n)
      discard(s.active.previousElementSibling);
  }
  if (n !== s.active) return moveTo(s, n, false);
  s.fraction = ratio();
  if (extendManga(s)) s.run = null;
  pump(s);
}
function changed() {
  const s = stream;
  if (!s || s.box.scrollTop === lastTop) return;
  if (s.ahead) return mangaChanged(s);
  lastTop = s.box.scrollTop;
  const nodes = [...s.list.children];
  const n = nodes.findLast((n) => n.offsetTop <= lastTop + 1) || nodes[0];
  if (n !== s.active) {
    moveTo(s, n, false);
    return;
  }
  s.fraction = ratio();
  if (!s.active.loaded)
    s.pendingOffset = Math.max(0, lastTop - s.active.offsetTop);
  if (ready && screen === "novel") save(true);
  pump(s);
}
function read(mode, i, j, restoring = false, resumeAction) {
  flush();
  tab = mode;
  show(mode);
  settings();
  const pos = work.positions?.[mode];
  index = i ?? pos?.index ?? 0;
  const same = pos?.index === index;
  page = j ?? (same ? pos.page : 0);
  $("btnMangaToNovel").hidden = compactManga.matches || !work.novel.length;
  $("btnNovelToManga").hidden = !work.manga.length;
  const novel = mode === "novel";
  const s = (stream = {
    past: [],
    ahead: novel ? null : new Map(),
    box: novel ? body : stage,
    list: $(novel ? "novelArticle" : "mangaPageFrame"),
    fraction: novel && same ? pos.ratio : 0,
    action: restoring ? null : (resumeAction ?? nextSequence()),
  });
  const node = leaf([index, page]);
  s.list.replaceChildren(node);
  mark(s, node);
  windowAround(s);
  align(s, s.fraction);
  let width = s.box.clientWidth;
  s.observer = new ResizeObserver(() => {
    if (s === stream) {
      if (novel || width !== s.box.clientWidth) {
        width = s.box.clientWidth;
        const previous = s.active.previousElementSibling;
        if (!novel && previous) {
          previous.style.removeProperty("--reserved");
          const slot = s.past.at(-1);
          slot.height = previous.offsetHeight;
          reserve(previous, slot.height);
        }
        s.active.style.removeProperty("min-height");
        align(s, s.fraction);
      } else {
        if (extendManga(s)) {
          s.run = null;
          pump(s);
        }
        s.fraction = ratio();
      }
      header();
    }
  });
  s.observer.observe(s.box);
  if (!novel) {
    ready = true;
    if (s.action) save(false, s.action);
  }
  pump(s);
}
stage.onscroll = changed;
// A scroll, pinch, drag or long press must not toggle the toolbar.
let tap;
stage.addEventListener("pointerdown", (e) => {
  tap = e.isPrimary && e.button === 0 && !e.target.closest("button") ? e : null;
});
function trackTap(e) {
  if (
    tap &&
    (tap.pointerId !== e.pointerId ||
      Math.hypot(e.clientX - tap.clientX, e.clientY - tap.clientY) > 8)
  )
    tap = null;
}
stage.addEventListener("pointermove", trackTap);
stage.addEventListener("pointerup", trackTap);
for (const event of ["pointercancel", "contextmenu", "wheel", "scroll"])
  stage.addEventListener(event, () => (tap = null), { passive: true });
stage.addEventListener("click", (e) => {
  const start = tap;
  tap = null;
  if (!start || e.timeStamp - start.timeStamp > 500 || screen !== "manga")
    return;
  // Let the viewport expand up the image at the bottom of the book.
  // Adding height below the last pixel would expose an empty strip.
  if (compactManga.matches) {
    const atEnd = stage.scrollHeight - stage.scrollTop - stage.clientHeight < 1;
    frame.classList.toggle("hud-hidden");
    if (atEnd && !adjacent(1)) stage.scrollTop = stage.scrollHeight;
    return;
  }
  // At the very end the larger desktop viewport would otherwise clamp scrollTop.
  const leaf = stream.active;
  const top = stage.scrollTop;
  const offset = top - leaf.offsetTop;
  const hidden = frame.classList.toggle("hud-hidden");
  if (hidden && !adjacent(1) && offset > 0)
    leaf.style.minHeight = `calc(100cqh + ${offset}px)`;
  else leaf.style.removeProperty("min-height");
  if (stage.scrollTop !== top) stage.scrollTop = top;
});
function step(d) {
  const target = adjacent(d);
  if (target)
    moveTo(
      stream,
      d > 0
        ? stream.active.nextElementSibling
        : stream.active.previousElementSibling,
      true,
    );
  else toast(d > 0 ? "已是最后一页" : "已是第一页");
}
function hud() {
  layout(() => frame.classList.toggle("hud-hidden"));
}
click("novelBody", hud);
click("btnMangaNext", () => step(1));
click("btnMangaPrev", () => step(-1));
function chapterStep(direction) {
  flush();
  const next =
    direction > 0
      ? stream.active.nextElementSibling
      : stream.active.previousElementSibling;
  if (next) moveTo(stream, next, true);
}
click("btnPrevNovel", () => chapterStep(-1));
click("btnNextNovel", () => chapterStep(1));
click("btnNovelToManga", () => resume(work, "manga"));
click("btnMangaToNovel", () => {
  closePanels();
  resume(work, "novel");
});
for (const [btn, pop] of Object.entries({
  btnDetailMore: "detailPopover",
  btnLibMore: "libPopover",
  btnNovelSettings: "novelSettingsPop",
})) {
  click(btn, (e) => {
    e.stopPropagation();
    const open = $(pop).classList.contains("open");
    closePanels();
    if (!open) $(pop).classList.add("open");
  });
}
document.addEventListener(
  "click",
  (e) => {
    if (
      document.querySelector(".popover.open") &&
      !e.target.closest(".popover,.icon-btn")
    ) {
      closePanels();
      e.stopPropagation();
    }
  },
  true,
);
for (const id of ["btnNovelToc", "btnMangaToc"])
  click(id, () => {
    closePanels();
    label("drawerTitle", tab === "novel" ? "章节目录" : "选话目录");
    rows("drawerList");
    $("drawerBackdrop").classList.add("open");
    document
      .querySelector("#drawerList .current")
      ?.scrollIntoView({ block: "center" });
  });
click("btnCloseDrawer", closePanels);
click("drawerBackdrop", (e) => {
  if (e.target === $("drawerBackdrop")) closePanels();
});
addEventListener("keydown", (e) => {
  if (e.key === "Escape") closePanels();
  if (
    screen === "manga" &&
    !document.querySelector(".open.popover,.open.drawer-backdrop") &&
    ["ArrowLeft", "ArrowRight"].includes(e.key)
  ) {
    e.preventDefault();
    step(e.key === "ArrowRight" ? 1 : -1);
  }
});
addEventListener("DOMContentLoaded", () => load(true).catch((e) => {
  if (!screen) {
    show("login");
    toast(e.message);
  }
}));

// Keep operator credentials out of the form and all browser storage.
{
  const dialog = $("sourceDialog");
  const fields = {
    repo: $("sourceRepo"),
    branch: $("sourceBranch"),
    directory: $("sourceDir"),
    title: $("sourceTitle"),
    minutes: $("sourceMinutes"),
  };
  const picker = $("sourceBook");
  let timer, ticket = 0, folder, current, books, repos, pending, message;
  function controls(locked) {
    pending = locked;
    picker.disabled = $("sourceAdd").disabled = locked;
    const busy = locked || !!current?.busy;
    for (const field of Object.values(fields)) field.disabled = busy || !repos.length;
    $("sourceSave").disabled = busy || !repos.length;
    $("sourceSync").disabled = busy || !current || !repos.includes(current.config.repo);
    $("sourceDisable").disabled = busy || !current;
  }
  function renderSource(fill) {
    if (!folder) {
      picker.replaceChildren(new Option("添加新书", ""),
        ...books.map(b => new Option(b.config.title, b.id)));
      picker.value = current?.id || "";
    }
    const cfg = current?.config;
    if (fill) {
      fields.title.readOnly = !!(folder || current);
      fields.title.value = cfg?.title || folder || "";
      fields.directory.value = cfg?.directory || ".";
      fields.branch.value = cfg?.branch || "main";
      fields.minutes.value = cfg?.minutes || 30;
    }
    const repo = (fill ? cfg?.repo : fields.repo.value) || repos[0];
    fields.repo.replaceChildren(...repos.map(r => new Option(r, r)));
    if (!repos.includes(repo)) {
      fields.repo.add(new Option(repo ? "授权已失效，请重选" : "暂无授权仓库", ""), 0);
    }
    fields.repo.value = repos.includes(repo) ? repo : "";
    controls(false);
    const time = t => new Date(t * 1000).toLocaleString("zh-CN");
    const s = current || {};
    label("sourceStatus", [
      s.busy ? "正在同步，关闭窗口后仍会继续" : cfg ? "已启用" : "未启用 · 保存后首次同步",
      s.active && ("当前快照 · " + s.active.title + " · " + (s.revision || "").slice(0, 12)),
      s.success && ("上次成功 · " + time(s.success)),
      s.checked && ("上次检查 · " + time(s.checked)),
    ].filter(Boolean).join("\n"));
    label("sourceError", message || s.error || (!repos.length ? "请先在服务器配置只读仓库授权。" : ""));
  }
  async function refreshSource(fill = false, target) {
    clearTimeout(timer);
    const request = ++ticket;
    try {
      const data = await api("sources");
      if (request !== ticket || !dialog.open) return;
      books = data.books.filter(b => b.config);
      repos = data.repos;
      const previous = current;
      if (folder || target) current = books.find(b => b.config.title === (folder || target));
      else if (previous) current = books.find(b => b.id === previous.id);
      else if (fill) current = books[0];
      renderSource(fill || current?.id !== previous?.id);
      if (!current?.busy) syncShelf();
    } catch (e) {
      if (request !== ticket || !dialog.open) return;
      label("sourceError", e.message);
      timer = setTimeout(() => refreshSource(fill, target), 4000);
      return;
    }
    timer = setTimeout(() => refreshSource(), current?.busy ? 900 : 6000);
  }
  function choose(id) {
    if (pending) return;
    ++ticket;
    clearTimeout(timer);
    current = books.find(b => b.id === id);
    message = "";
    renderSource(true);
    timer = setTimeout(() => refreshSource(), current?.busy ? 900 : 6000);
  }
  picker.onchange = () => choose(picker.value);
  click("sourceAdd", () => {
    choose("");
    fields.title.focus();
  });
  async function change(method, data) {
    if (pending || current?.busy) return;
    const request = ++ticket;
    clearTimeout(timer);
    controls(true);
    message = "";
    const path = current ? "sources/" + encodeURIComponent(current.id) +
      (method === "POST" ? "/sync" : "") : "sources";
    try {
      await api(path, data, method);
    } catch (e) {
      if (request !== ticket || !dialog.open) return;
      message = e.message;
      return refreshSource();
    }
    if (request !== ticket || !dialog.open) return;
    await refreshSource(true, data?.title);
  }
  function openSource(book) {
    closePanels();
    folder = book?.folder;
    current = null;
    repos = books = [];
    message = "";
    $("sourceChooser").hidden = !!folder;
    label("sourceHeading", folder ? "本书 Git 书源" : "Git 书源");
    renderSource(true);
    controls(true);
    label("sourceStatus", "正在读取书源…");
    label("sourceError", "");
    dialog.showModal();
    dialog.scrollTop = 0;
    refreshSource(true);
  }
  click("btnSource", () => openSource());
  click("btnDetailSource", () => openSource(work));
  dialog.onclose = async () => {
    ++ticket;
    clearTimeout(timer);
    if (!folder || screen !== "detail") return;
    const before = serial;
    try {
      const data = await api("works");
      if (before !== serial || dialog.open || data.version === version) return;
      works = data.works;
      version = data.version;
      const latest = works.find(b => b.id === work.id);
      if (!latest) return shelf();
      work = latest;
      detail(tab);
    } catch { /* Keep the current view when offline. */ }
  };
  click("sourceClose", () => dialog.close());
  click("sourceSync", () => change("POST", {}));
  click("sourceDisable", () => {
    if (current && confirm("停用《" + current.config.title + "》的 Git 书源？仅移除这本书的同步快照，本地文件和阅读进度会保留。"))
      change("DELETE");
  });
  $("sourceForm").onsubmit = event => {
    event.preventDefault();
    const cfg = {};
    for (const key in fields) cfg[key] = fields[key].value.trim();
    cfg.minutes = Number(cfg.minutes);
    if (!current && books.some(b => b.config.title === cfg.title)) {
      label("sourceError", message = "该书已有书源，请从上方列表选择后编辑。");
      return;
    }
    change(current ? "PUT" : "POST", cfg);
  };
}
