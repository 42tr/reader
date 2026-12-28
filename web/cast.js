"use strict";

// Keep the camera independent of the browser viewport and the reading stream.
function camera(stage, layer, prefix, width, height) {
  const fingers = new Map();
  let zoom = 1,
    cx = width / 2,
    cy = height / 2,
    scale = 1;
  let moved = false;
  const clamp = (n, lo, hi) => Math.max(lo, Math.min(hi, n));
  function draw() {
    const w = stage.clientWidth,
      h = stage.clientHeight;
    if (!w || !h) return;
    scale = zoom * Math.min(w / width, h / height);
    const dx = Math.min(width / 2, w / (2 * scale));
    const dy = Math.min(height / 2, h / (2 * scale));
    cx = clamp(cx, dx, width - dx);
    cy = clamp(cy, dy, height - dy);
    layer.style.transform = `translate(${w / 2 - cx * scale}px,${h / 2 - cy * scale}px) scale(${scale})`;
    stage.dataset.zoom = zoom.toFixed(2);
    $(prefix + "Minus").disabled = zoom <= 1;
    $(prefix + "Plus").disabled = zoom >= 12;
  }
  // Keep the image point under the pointer (or moving pinch midpoint) fixed.
  function change(ratio, x = 0, y = 0, dx = 0, dy = 0) {
    const next = clamp(zoom * ratio, 1, 12);
    cx += (x * (1 - zoom / next) - dx) / scale;
    cy += (y * (1 - zoom / next) - dy) / scale;
    zoom = next;
    draw();
  }
  click(prefix + "Plus", () => change(1.5));
  click(prefix + "Minus", () => change(1 / 1.5));
  click(prefix + "Fit", () => change(1 / zoom));
  function point(event) {
    const r = stage.getBoundingClientRect();
    return [
      event.clientX - r.left - r.width / 2,
      event.clientY - r.top - r.height / 2,
    ];
  }
  stage.onwheel = (event) => {
    event.preventDefault();
    change(
      Math.exp(-event.deltaY * (event.deltaMode ? 0.05 : 0.003)),
      ...point(event),
    );
  };
  function gesture() {
    const [a, b = a] = fingers.values();
    return [
      (a[0] + b[0]) / 2,
      (a[1] + b[1]) / 2,
      Math.hypot(a[0] - b[0], a[1] - b[1]),
    ];
  }
  let origin;
  stage.onpointerdown = (event) => {
    if (event.button !== 0) return;
    origin = point(event);
    fingers.set(event.pointerId, origin);
    moved = fingers.size > 1;
    if (event.isTrusted) event.target.setPointerCapture(event.pointerId);
  };
  stage.onpointermove = (event) => {
    if (!fingers.has(event.pointerId)) return;
    const [x, y, d] = gesture();
    const p = point(event);
    if (!moved && Math.hypot(p[0] - origin[0], p[1] - origin[1]) < 5) return;
    moved = true;
    fingers.set(event.pointerId, p);
    const [u, v, r] = gesture();
    change(d && r ? r / d : 1, u, v, u - x, v - y);
  };
  stage.onpointercancel = stage.onpointerup = (e) =>
    fingers.delete(e.pointerId);
  const observer = new ResizeObserver(draw);
  observer.observe(stage);
  draw();
  return {
    dispose() {
      observer.disconnect();
      stage.onpointerdown =
        stage.onpointermove =
        stage.onpointercancel =
        stage.onpointerup =
        stage.onwheel =
          null;
      for (const name of ["Minus", "Plus", "Fit"]) click(prefix + name, null);
    },
    reveal(node) {
      if (zoom > 1) {
        cx = node.x;
        cy = node.y;
        draw();
      }
    },
    dragged: () => moved,
  };
}

(() => {
  const dialog = $("castDialog"),
    viewer = $("castViewer"),
    map = $("castMap");
  let graph, cameraMap, cameraPage, selected;
  function svg(parent, tag, attrs, value) {
    const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    if (value) node.textContent = value;
    parent.append(node);
    return node;
  }
  function render() {
    const group = svg(map, "g", {});
    const defs = svg(group, "defs", {});
    for (const id of ["normal", "active"]) {
      const marker = svg(defs, "marker", {
        id: "arrow-" + id,
        markerWidth: 13,
        markerHeight: 13,
        refX: 12,
        refY: 6.5,
        orient: "auto-start-reverse",
        markerUnits: "userSpaceOnUse",
      });
      svg(marker, "path", {
        d: "M0 1L12 6.5L0 12Z",
        fill: id === "normal" ? "var(--rule)" : "var(--app-accent)",
      });
    }
    const lines = svg(group, "g", { "aria-hidden": true }),
      labels = svg(group, "g", { "aria-hidden": true });
    for (const e of graph.edges) {
      e.line = svg(lines, "g", { class: "cast-edge" });
      svg(e.line, "path", { d: e.path, class: "under" });
      e.pathNode = svg(e.line, "path", { d: e.path });
      if (e.kind === "unknown")
        e.pathNode.setAttribute("stroke-dasharray", "7 6");
      e.text = svg(
        labels,
        "text",
        { x: e.x, y: e.y + 7, class: "cast-label" },
        e.label,
      );
    }
    const picker = $("castPicker");
    picker.length = 1;
    for (const n of graph.nodes) {
      picker.add(new Option(n.name, n.name));
      const g = svg(group, "g", {
        class: n.group,
        transform: `translate(${n.x} ${n.y})`,
        "data-name": n.name,
        role: "button",
        tabindex: 0,
        "aria-label": n.name + "，" + n.identity,
      });
      svg(g, "rect", {
        class: "target",
        x: -80,
        y: -70,
        width: 160,
        height: 140,
      });
      svg(g, "rect", {
        x: -74,
        y: -40,
        width: 148,
        height: 80,
        rx: n.group === "org" ? 6 : 20,
      });
      svg(g, "text", { class: "cast-name", y: -2 }, n.name);
      svg(g, "text", { class: "cast-role", y: 25 }, n.role);
      g.onclick = (event) => {
        if (!event.detail || !cameraMap.dragged()) navigate(n);
      };
      g.onkeydown = (event) => {
        if (["Enter", " "].includes(event.key)) {
          event.preventDefault();
          navigate(n);
        }
      };
      g.onfocus = () => {
        if (g.matches(":focus-visible") && !selected) cameraMap?.reveal(n);
      };
      n.element = g;
    }
    cameraMap = camera(map, group, "cast", graph.width, graph.height);
  }
  function relations(node) {
    const links = new Map();
    for (const e of graph.edges) {
      const from = e.a === node?.name,
        hit = from || e.b === node?.name;
      const marker = hit ? "url(#arrow-active)" : "url(#arrow-normal)";
      if (e.kind !== "unknown") e.pathNode.setAttribute("marker-end", marker);
      if (e.kind === "both") e.pathNode.setAttribute("marker-start", marker);
      for (const part of [e.line, e.text]) {
        part.classList.toggle("direct", hit);
        part.classList.toggle("muted", !!node && !hit);
        if (hit) part.parentNode.append(part);
      }
      if (!hit) continue;
      const other = from ? e.b : e.a;
      if (!links.has(other)) links.set(other, []);
      links.get(other).push(e.note);
    }
    $("castLinks").replaceChildren();
    for (const n of graph.nodes) {
      n.element.setAttribute("aria-pressed", n === node);
      n.element.classList.toggle(
        "muted",
        !!node && node !== n && !links.has(n.name),
      );
      if (!links.has(n.name)) continue;
      const button = el("button", "");
      button.dataset.target = n.name;
      button.append(
        el("b", "", n.name),
        el("span", "", links.get(n.name).join(" · ")),
      );
      button.onclick = () => navigate(n);
      $("castLinks").append(button);
    }
  }
  // Use the authenticated, versioned image route without entering read().
  function image(n) {
    const img = new Image();
    img.alt = n.caption;
    img.src = imageSource([n.ep - 1, n.page - 1]).url;
    img.draggable = false;
    img.onerror = () => {
      img.alt = "原页加载失败，请重新打开";
    };
    return img;
  }
  function panel(n) {
    const prev = selected;
    selected = n;
    $("castPicker").selectedIndex = graph.nodes.indexOf(n) + 1;
    relations(n);
    $("castPanel").hidden = !n;
    $("castArt").replaceChildren();
    if (!n) {
      prev?.element.focus({ preventScroll: true });
      return;
    }
    $("castScroll").classList.toggle("portrait", n.kind === "portrait");
    label("castName", n.name);
    label("castIdentity", n.identity);
    label("castBio", n.bio);
    label("castCaption", n.caption);
    label("pageTitle", `第 ${n.ep} 话 · 第 ${n.page} 页`);
    label(
      "castSource",
      (n.kind === "scene" ? "相关场景" : "人物手绘") +
        " · " +
        $("pageTitle").textContent +
        "　查看原页 ↗",
    );
    const img = image(n),
      [x, y, w, h] = n.box;
    img.style.cssText = `width:${100 / w}%;left:${(-100 * x) / w}%;top:${(-100 * y) / h}%`;
    img.onload = () => {
      if (img.isConnected)
        $("castArt").style.aspectRatio =
          (img.naturalWidth * w) / (img.naturalHeight * h);
    };
    $("castArt").style.aspectRatio = "1.6";
    $("castArt").append(img);
    $("castScroll").scrollTop = 0;
    $("castDismiss").focus({ preventScroll: true });
    cameraMap.reveal(n);
  }
  function sync() {
    const state = history.state;
    if (!graph) return;
    if (viewer.open && !state?.page) {
      viewer.close();
      cameraPage?.dispose();
      cameraPage = null;
      $("castPage").replaceChildren();
      $("castArt").focus({ preventScroll: true });
    }
    if (state?.cast !== work.id) {
      dialog.close();
      cameraMap.dispose();
      map.replaceChildren();
      $("castPanel").hidden = true;
      $("castLinks").replaceChildren();
      $("castArt").replaceChildren();
      $("castPicker").length = 1;
      for (const id of [
        "castName",
        "castIdentity",
        "castBio",
        "castCaption",
        "castSource",
        "pageTitle",
      ])
        label(id, "");
      graph = selected = cameraMap = null;
      return;
    }
    const node = graph.nodes[state.index];
    if (node !== selected || !node) panel(node);
    if (state.page && !viewer.open) {
      viewer.showModal();
      const img = image(node);
      img.onload = () => {
        if (img.isConnected)
          cameraPage = camera(
            $("castPage"),
            img,
            "page",
            img.naturalWidth,
            img.naturalHeight,
          );
      };
      $("castPage").replaceChildren(img);
    }
  }
  // One history entry per layer. Following a relationship replaces the panel.
  function navigate(n, page = false) {
    const method = n && selected && !page ? "replaceState" : "pushState";
    history[method](
      { cast: work.id, index: graph.nodes.indexOf(n), page },
      "",
      "#cast",
    );
    sync();
  }
  async function openCast(forward = false) {
    if (screen !== "detail" || !work?.has_cast || dialog.open) return;
    const ticket = serial;
    const data = await api("works/" + work.id + "/cast");
    if (ticket !== serial || dialog.open || (forward && !history.state?.cast))
      return;
    graph = data;
    dialog.showModal();
    render();
    if (forward) sync();
    else navigate();
  }
  $("castPicker").onchange = (event) =>
    navigate(graph.nodes[event.target.selectedIndex - 1]);
  click("castEntry", () => openCast());
  click("castArt", () => navigate(selected, true));
  for (const id of ["castDismiss", "castReturn"])
    click(id, () => history.back());
  click("castClose", () => history.go(selected ? -2 : -1));
  for (const box of [dialog, viewer])
    box.oncancel = (event) => {
      event.preventDefault();
      history.back();
    };
  addEventListener("popstate", () => {
    if (graph) sync();
    else if (work && history.state?.cast === work.id) openCast(true);
  });
})();
