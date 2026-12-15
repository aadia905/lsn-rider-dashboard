// The live map: OpenStreetMap tiles and a pin per rider on shift, from the operator-only feed, refreshed every 30 seconds.
// No library: Web Mercator tiles positioned by hand. Drag, wheel, double-click, arrow keys and the +/- buttons move it.
(() => {
  "use strict";
  const el = document.getElementById("map");
  if (!el) return;
  const TILE = 256, MIN_Z = 3, MAX_Z = 18, REFRESH_MS = 30000;
  const tileLayer = el.querySelector(".map-tiles"), pinLayer = el.querySelector(".map-pins");
  const status = document.getElementById("map-status");
  const tiles = new Map();  // "z/x/y" -> img, kept while on screen
  let pins = [], fitted = false, z = 11, cx = 0, cy = 0;

  const size = (zoom) => TILE * 2 ** zoom;
  function project(lat, lng, zoom) {
    const s = Math.sin((Math.max(-85, Math.min(85, lat)) * Math.PI) / 180);
    return [((lng + 180) / 360) * size(zoom), (0.5 - Math.log((1 + s) / (1 - s)) / (4 * Math.PI)) * size(zoom)];
  }
  function centreOn(lat, lng) { [cx, cy] = project(lat, lng, z); }

  function draw() {
    const w = el.clientWidth, h = el.clientHeight, left = cx - w / 2, top = cy - h / 2, n = 2 ** z;
    const keep = new Set();
    for (let tx = Math.floor(left / TILE); tx <= Math.floor((left + w) / TILE); tx++) {
      for (let ty = Math.max(0, Math.floor(top / TILE)); ty <= Math.min(n - 1, Math.floor((top + h) / TILE)); ty++) {
        const key = `${z}/${tx}/${ty}`;
        keep.add(key);
        let img = tiles.get(key);
        if (!img) {
          img = document.createElement("img");
          img.alt = "";
          img.draggable = false;
          img.decoding = "async";
          img.src = `https://tile.openstreetmap.org/${z}/${((tx % n) + n) % n}/${ty}.png`;  // x wraps round the date line
          tileLayer.appendChild(img);
          tiles.set(key, img);
        }
        img.style.transform = `translate(${Math.round(tx * TILE - left)}px, ${Math.round(ty * TILE - top)}px)`;
      }
    }
    for (const [key, img] of tiles) if (!keep.has(key)) { img.remove(); tiles.delete(key); }
    for (const pin of pins) {
      const [x, y] = project(pin.lat, pin.lng, z);
      pin.el.style.transform = `translate(${Math.round(x - left)}px, ${Math.round(y - top)}px)`;
    }
  }

  function zoomAt(px, py, dz) {
    const nz = Math.max(MIN_Z, Math.min(MAX_Z, z + dz));
    if (nz === z) return;
    const w = el.clientWidth, h = el.clientHeight, scale = 2 ** (nz - z);
    cx = (cx + px - w / 2) * scale - (px - w / 2);  // keep the point under the cursor where it is
    cy = (cy + py - h / 2) * scale - (py - h / 2);
    z = nz;
    draw();
  }

  function fit(riders) {
    if (!riders.length) return;
    const lats = riders.map((r) => r.lat), lngs = riders.map((r) => r.lng);
    const w = el.clientWidth - 80, h = el.clientHeight - 80;
    for (z = 15; z > MIN_Z; z--) {
      const [x1, y1] = project(Math.max(...lats), Math.min(...lngs), z), [x2, y2] = project(Math.min(...lats), Math.max(...lngs), z);
      if (x2 - x1 <= w && y2 - y1 <= h) break;
    }
    centreOn((Math.max(...lats) + Math.min(...lats)) / 2, (Math.max(...lngs) + Math.min(...lngs)) / 2);
  }

  function show(riders) {
    pinLayer.replaceChildren();
    pins = riders.map((r) => {
      const a = document.createElement("a");
      a.className = "map-pin" + (r.minutes >= 5 ? " is-stale" : "");
      a.href = r.url;
      a.textContent = r.staff_id;
      a.title = `${r.name}, seen ${r.minutes} min ago`;
      a.setAttribute("aria-label", a.title);
      pinLayer.appendChild(a);
      return { el: a, lat: r.lat, lng: r.lng };
    });
    if (!fitted) { fit(riders); fitted = true; }
    draw();
  }

  async function refresh() {
    if (document.hidden) return;
    try {
      const response = await fetch(el.dataset.feed, { credentials: "same-origin", headers: { Accept: "application/json" } });
      if (!response.ok || !(response.headers.get("Content-Type") || "").includes("json")) throw new Error(String(response.status));
      const { riders } = await response.json();
      show(riders);
      status.textContent = `${riders.length} on shift · updated ${new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}`;
    } catch {
      status.textContent = "Couldn't update the map. If you've been logged out, reload the page.";
    }
  }

  // Dragging (mouse, pen and one finger)
  let drag = null;
  el.addEventListener("pointerdown", (e) => {
    if (e.target.closest("a, button")) return;
    drag = { x: e.clientX, y: e.clientY };
    el.setPointerCapture(e.pointerId);
  });
  el.addEventListener("pointermove", (e) => {
    if (!drag) return;
    cx -= e.clientX - drag.x;
    cy -= e.clientY - drag.y;
    drag = { x: e.clientX, y: e.clientY };
    draw();
  });
  const stop = () => { drag = null; };
  el.addEventListener("pointerup", stop);
  el.addEventListener("pointercancel", stop);

  let lastWheel = 0;
  el.addEventListener("wheel", (e) => {
    e.preventDefault();
    if (e.timeStamp - lastWheel < 250) return;  // a trackpad swipe sends dozens of events: one zoom step each
    lastWheel = e.timeStamp;
    const box = el.getBoundingClientRect();
    zoomAt(e.clientX - box.left, e.clientY - box.top, e.deltaY < 0 ? 1 : -1);
  }, { passive: false });
  el.addEventListener("dblclick", (e) => {
    if (e.target.closest("a, button")) return;
    const box = el.getBoundingClientRect();
    zoomAt(e.clientX - box.left, e.clientY - box.top, 1);
  });
  el.addEventListener("keydown", (e) => {
    if (e.target !== el) return;
    const step = 100, moves = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] };
    if (moves[e.key]) { cx += moves[e.key][0]; cy += moves[e.key][1]; draw(); }
    else if (e.key === "+" || e.key === "=") zoomAt(el.clientWidth / 2, el.clientHeight / 2, 1);
    else if (e.key === "-") zoomAt(el.clientWidth / 2, el.clientHeight / 2, -1);
    else return;
    e.preventDefault();
  });
  el.querySelectorAll("[data-zoom]").forEach((b) =>
    b.addEventListener("click", () => zoomAt(el.clientWidth / 2, el.clientHeight / 2, Number(b.dataset.zoom))));
  // On a touch screen the map would swallow every swipe and trap the page: it pans only after "Move the map" is switched on.
  if (matchMedia("(pointer: coarse)").matches) {
    const p = document.createElement("p"), b = document.createElement("button");
    p.className = "map-touch";
    b.type = "button"; b.className = "btn secondary small"; b.setAttribute("aria-pressed", "false");
    const label = () => { b.textContent = el.classList.contains("is-active") ? "Done moving the map" : "Move the map"; };
    b.addEventListener("click", () => { b.setAttribute("aria-pressed", String(el.classList.toggle("is-active"))); label(); });
    label();
    p.appendChild(b);
    el.after(p);
  }
  window.addEventListener("resize", draw);
  document.addEventListener("visibilitychange", refresh);

  const [lat, lng] = el.dataset.centre.split(",").map(Number);
  centreOn(lat, lng);
  draw();
  refresh();
  setInterval(refresh, REFRESH_MS);
})();
