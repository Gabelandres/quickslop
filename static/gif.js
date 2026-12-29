"use strict";
// The GIF tab. Shares its helpers and the live state with app.js and pictures.js.

const gifVideo = $("gifVideo");
const SPEEDS = [0.1, 0.25, 0.5, 0.75, 1, 1.25, 1.5, 2, 3, 4, 6, 8];
const WAYS = [["forward", "Forwards"], ["back", "Backwards"], ["bounce", "Back and forth"]];
const FONTS = {
  meme: ["700", "condensed", '"Futura Condensed Extra Bold", Bahnschrift, "Arial Narrow", sans-serif'],
  impact: ["400", "normal", 'Impact, "Arial Black", sans-serif'],
  plain: ["700", "normal", 'Arial, "Segoe UI", sans-serif'],
  comic: ["700", "normal", '"Comic Sans MS", cursive'],
};

let parts = [];            // Each has start, end, speed (a place in SPEEDS), times and way.
let current = 0;           // The part being worked on.
let gifSubject = "";       // What the tab is set up for.
let stale = false;         // A setting changed while the tab was hidden.
let view = { start: 0, end: 1 };  // The stretch of video the timeline shows.
const SHORT = 12;          // Seconds. Videos up to this long fit on the timeline whole.

async function loadOpenings() {
  if ($("opening").options.length) return;
  const answer = await fetch("/openings").catch(() => null);
  if (!answer?.ok) return;
  $("opening").replaceChildren(...(await answer.json()).map((o) => new Option(o.name, o.id)));
}

// ---------------------------------------------------------------- setting up

function drawGif(open) {
  const source = state.source, still = state.still;
  if (!source) gifSubject = still ? gifSubject : "";
  if (!open) return;
  $("makeGif").hidden = Boolean(state.job);
  drawGifResults();

  const id = still ? still.id : source.id;
  if (!still) {
    const url = `/media/${id}?converted=${Number(source.converted)}`;
    if (gifVideo.dataset.url !== url) { gifVideo.dataset.url = url; gifVideo.src = url; }
  }
  if (id === gifSubject) {
    if (stale && !state.job) { stale = false; sketch(); }
    return;
  }
  gifSubject = id;
  $("panes").classList.toggle("single", Boolean(still));
  for (const box of ["gifSource", "gifTrim"]) $(box).hidden = Boolean(still);
  $("lengthRow").hidden = !still;
  $("gifPreview").hidden = true;
  if (!still) {
    // Start from the Video tab's trim if it's already GIF-sized.
    const short = sel.end - sel.start <= 10 && sel.end <= source.duration + 0.01;
    const start = short ? sel.start : Math.min(sel.start, source.duration - 0.5);
    parts = [newPart(Math.max(0, start), short ? sel.end : Math.min(source.duration, start + 3))];
    current = 0;
    $("gifOverview").hidden = $("zoomIn").hidden = $("zoomOut").hidden = source.duration <= SHORT;
    drawFilm(source, $("gifWhole"));
    const length = parts[0].end - parts[0].start;
    setView(parts[0].start - length * 2.5, Math.max(SHORT, length * 6));
  }
  sketch();
}
const newPart = (start, end) => ({ start, end, speed: SPEEDS.indexOf(1), times: 1, way: "forward" });

const partLength = (p) => ((p.end - p.start) / SPEEDS[p.speed]) * p.times * (p.way === "bounce" ? 2 : 1);

// ---------------------------------------------------------------- parts

/** Zooms or moves the timeline. The strip above it always shows the whole video. */
let viewTimer = 0;
function setView(start, length) {
  const source = state.source, total = source.duration;
  length = total <= SHORT ? total : clamp(length, 4, total);
  start = clamp(start, 0, total - length);
  view = { start, end: start + length };
  $("gifView").style.left = `${(start / total) * 100}%`;
  $("gifView").style.width = `${(length / total) * 100}%`;
  drawParts();
  drawGifPlayhead();
  clearTimeout(viewTimer);
  viewTimer = setTimeout(() => drawFilm(source, $("gifFilm"), view.start, view.end), 200);
}
const viewLength = () => view.end - view.start;
function zoom(by, around = (parts[current].start + parts[current].end) / 2) {
  const length = clamp(viewLength() * by, 4, state.source.duration);
  setView(around - ((around - view.start) / viewLength()) * length, length);
}
/** Brings a part into view if any of it is outside. */
function showPart(part) {
  if (part.start >= view.start && part.end <= view.end) return;
  const length = Math.max(viewLength(), (part.end - part.start) * 1.5);
  setView((part.start + part.end - length) / 2, length);
}

function drawParts() {
  const total = state.source.duration;
  $("partMarks").replaceChildren(...parts.map((part) => {
    const mark = document.createElement("b");
    mark.style.left = `${(part.start / total) * 100}%`;
    mark.style.width = `${((part.end - part.start) / total) * 100}%`;
    return mark;
  }));
  $("partWindows").replaceChildren(...parts.map((part, index) => {
    const box = document.createElement("div");
    box.className = "part-window" + (index === current ? " on" : "");
    box.dataset.index = index;
    box.style.left = `${((part.start - view.start) / viewLength()) * 100}%`;
    box.style.width = `${((part.end - part.start) / viewLength()) * 100}%`;
    box.innerHTML = `<i data-edge="start"></i><b>${parts.length > 1 ? index + 1 : ""}</b><i data-edge="end"></i>`;
    return box;
  }));
  if ($("parts").childElementCount !== parts.length) $("parts").replaceChildren(...parts.map((_, index) => partRow(index)));
  [...$("parts").children].forEach((row, index) => fillRow(row, index));
  $("gifLength").textContent = `${parts.reduce((sum, p) => sum + partLength(p), 0).toFixed(1)} s`;
}

function partRow(index) {
  const row = document.createElement("li");
  row.innerHTML = `<button class="name" type="button"></button>
    <label>Start <input class="time" data-k="start" type="text" autocomplete="off"></label>
    <label>End <input class="time" data-k="end" type="text" autocomplete="off"></label>
    <label>Speed <span class="slider"><input type="range" data-k="speed" min="0" max="${SPEEDS.length - 1}" step="1"><output></output></span></label>
    <label>Repeat <input type="number" data-k="times" min="1" max="20" step="1"></label>
    <label><span class="sr">Direction</span><select data-k="way"></select></label>
    <button class="quiet remove" type="button">Remove</button>`;
  row.querySelector("select").append(...WAYS.map(([value, name]) => new Option(name, value)));
  row.querySelector(".name").onclick = () => choosePart(index);
  row.addEventListener("focusin", (event) => { if (event.target.dataset.k) choosePart(index); });
  row.querySelector(".remove").onclick = () => {
    parts.splice(index, 1);
    current = Math.min(current, parts.length - 1);
    $("parts").replaceChildren();
    drawParts();
    sketch();
  };
  row.addEventListener("input", (event) => {
    if (event.target.dataset.k !== "speed") return;
    parts[index].speed = Number(event.target.value);
    drawParts();
  });
  row.addEventListener("change", (event) => {
    const part = parts[index], key = event.target.dataset.k, value = event.target.value;
    if (key === "start" || key === "end") {
      const time = readClock(value);
      if (time !== null) {
        placeEdge(index, key, time);
        gifVideo.pause();
        gifVideo.currentTime = part[key];
        showPart(part);
      }
    } else if (key === "times") part.times = clamp(Math.round(Number(value)) || 1, 1, 20);
    else if (key === "way") part.way = value;
    event.target.blur();
    drawParts();
    sketch();
  });
  return row;
}

function fillRow(row, index) {
  const part = parts[index];
  row.classList.toggle("on", index === current && parts.length > 1);
  row.querySelector(".name").textContent = `Part ${index + 1}`;
  row.querySelector(".remove").hidden = parts.length === 1;
  const put = (key, value) => {
    const field = row.querySelector(`[data-k=${key}]`);
    if (document.activeElement !== field || field.type === "range") field.value = value;
  };
  put("start", clock(part.start, true));
  put("end", clock(part.end, true));
  put("speed", part.speed);
  put("times", part.times);
  put("way", part.way);
  row.querySelector("output").textContent = `${SPEEDS[part.speed]}×`;
}

function choosePart(index) {
  if (index === current) return;
  current = index;
  gifVideo.pause();
  gifVideo.currentTime = parts[index].start;
  showPart(parts[index]);
  drawParts();
}

/** Setting an edge past the other one moves the whole part along. */
function placeEdge(index, edge, time) {
  const part = parts[index], length = part.end - part.start;
  time = clamp(time, 0, state.source.duration);
  if (edge === "start") movePart(index, time, time >= part.end ? Math.min(state.source.duration, time + length) : part.end, edge);
  else movePart(index, time <= part.start ? Math.max(0, time - length) : part.start, time, edge);
}

/** Keeps a part inside the video and at least a tenth of a second long. */
function movePart(index, start, end, edge) {
  const total = state.source.duration, least = Math.min(0.1, total);
  if (edge === "end") end = clamp(end, start + least, total);
  else start = clamp(start, 0, end - least);
  Object.assign(parts[index], { start: clamp(start, 0, total - least), end: clamp(end, least, total) });
}

$("addPart").onclick = () => {
  const total = state.source.duration, last = parts[current];
  const start = last.end + 0.5 < total ? last.end : 0;
  parts.push(newPart(start, Math.min(total, start + Math.min(2, last.end - last.start))));
  current = parts.length - 1;
  gifVideo.pause();
  gifVideo.currentTime = start;
  showPart(parts[current]);
  drawParts();
  sketch();
};

$("gifTrack").addEventListener("pointerdown", (event) => {
  if (event.button) return;
  event.preventDefault();
  const track = $("gifTrack"), box = track.getBoundingClientRect(), total = state.source.duration;
  const timeAt = (e) => view.start + clamp((e.clientX - box.left) / box.width, 0, 1) * viewLength();
  const holder = event.target.closest(".part-window"), edge = event.target.dataset.edge;
  if (holder) choosePart(Number(holder.dataset.index));
  const index = current, origin = { ...parts[index] }, startX = event.clientX;
  let moved = false;
  gifVideo.pause();
  track.setPointerCapture(event.pointerId);
  const move = (e) => {
    if (!moved && Math.abs(e.clientX - startX) < 3) return;
    moved = true;
    const by = ((e.clientX - startX) / box.width) * viewLength();
    if (holder && edge === "start") movePart(index, origin.start + by, origin.end, "start");
    else if (holder && edge === "end") movePart(index, origin.start, origin.end + by, "end");
    else if (holder) {
      const start = clamp(origin.start + by, 0, total - (origin.end - origin.start));
      Object.assign(parts[index], { start, end: start + origin.end - origin.start });
    } else return seekGif(timeAt(e));
    seekGif(edge === "end" ? parts[index].end : parts[index].start);
    drawParts();
  };
  const up = (e) => {
    if (!moved) seekGif(timeAt(e));
    else if (holder) { showPart(parts[index]); sketch(); }
    for (const kind of ["pointerup", "pointercancel"]) track.removeEventListener(kind, up);
    track.removeEventListener("pointermove", move);
  };
  track.addEventListener("pointermove", move);
  for (const kind of ["pointerup", "pointercancel"]) track.addEventListener(kind, up);
});

$("gifTrack").addEventListener("wheel", (event) => {
  if (state.source.duration <= SHORT || (!event.deltaY && !event.deltaX)) return;
  event.preventDefault();
  const box = $("gifTrack").getBoundingClientRect();
  if (event.shiftKey || !event.deltaY) return setView(view.start + Math.sign(event.deltaX || event.deltaY) * viewLength() * 0.15, viewLength());
  zoom(event.deltaY > 0 ? 1.3 : 1 / 1.3, view.start + ((event.clientX - box.left) / box.width) * viewLength());
}, { passive: false });
$("zoomIn").onclick = () => zoom(0.5);
$("zoomOut").onclick = () => zoom(2);

$("gifOverview").addEventListener("pointerdown", (event) => {
  if (event.button) return;
  event.preventDefault();
  const strip = $("gifOverview"), box = strip.getBoundingClientRect();
  strip.setPointerCapture(event.pointerId);
  const go = (e) => {
    const time = clamp((e.clientX - box.left) / box.width, 0, 1) * state.source.duration;
    setView(time - viewLength() / 2, viewLength());
    seekGif(time);
  };
  const done = () => {
    strip.removeEventListener("pointermove", go);
    for (const kind of ["pointerup", "pointercancel"]) strip.removeEventListener(kind, done);
  };
  go(event);
  strip.addEventListener("pointermove", go);
  for (const kind of ["pointerup", "pointercancel"]) strip.addEventListener(kind, done);
});

// ---- finding the moment. The GIF preview shows the parts themselves.

function seekGif(time) {
  gifVideo.currentTime = time;
  drawGifPlayhead();
}
function drawGifPlayhead() {
  if (!state.source) return;
  const along = (gifVideo.currentTime - view.start) / viewLength();
  $("gifPlayhead").hidden = along < 0 || along > 1;
  $("gifPlayhead").style.left = `${along * 100}%`;
  $("gifNow").textContent = clock(gifVideo.currentTime, true);
}
function follow() {
  if (!state.source) return;
  const now = gifVideo.currentTime;
  if (!gifVideo.paused && (now > view.end || now < view.start)) setView(now - viewLength() * 0.05, viewLength());
  drawGifPlayhead();
  if (!gifVideo.paused) requestAnimationFrame(follow);
}
$("gifPlay").onclick = () => {
  if (!gifVideo.paused) return gifVideo.pause();
  gifVideo.play().catch(() => {});
};
gifVideo.muted = true;
gifVideo.addEventListener("play", () => { $("gifPlay").textContent = "Pause"; follow(); });
gifVideo.addEventListener("pause", () => { $("gifPlay").textContent = "Play"; });
gifVideo.addEventListener("seeked", drawGifPlayhead);
gifVideo.addEventListener("loadedmetadata", () => {
  if (!gifVideo.videoWidth) previewFailed();
  else if (parts[current]) gifVideo.currentTime = parts[current].start;
});
gifVideo.addEventListener("error", () => { if (gifVideo.error?.code >= 3) previewFailed(); });
for (const [id, edge] of [["partStart", "start"], ["partEnd", "end"]]) {
  $(id).onclick = () => {
    placeEdge(current, edge, gifVideo.currentTime);
    showPart(parts[current]);
    drawParts();
    sketch();
  };
}

// ---------------------------------------------------------------- caption
//
// Drawn here rather than by the server, so that emoji and every language work,
// and so that the preview and the finished GIF use exactly the same picture.

function drawCaption(width) {
  const text = $("caption").value.replace(/\s+$/, "");
  if (!text.trim()) return null;
  const [weight, stretch, family] = FONTS[$("font").value];
  const size = Math.max(9, width * Number($("textSize").value)), room = width * 0.92;
  const canvas = document.createElement("canvas"), pen = canvas.getContext("2d");
  const ready = () => {
    pen.fontStretch = stretch;
    pen.font = `${weight} ${size}px ${family}`;
    pen.textAlign = "center";
    pen.textBaseline = "middle";
  };
  ready();
  const wrap = (paragraph, room) => {
    const lines = [];
    let line = "";
    for (const word of paragraph.split(/(?<=\s)/)) {
      if (pen.measureText(line + word.trimEnd()).width <= room) { line += word; continue; }
      if (line) lines.push(line);
      line = "";
      for (const letter of new Intl.Segmenter().segment(word)) {  // A word wider than the bar gets split.
        if (line && pen.measureText(line + letter.segment.trimEnd()).width > room) { lines.push(line); line = ""; }
        line += letter.segment;
      }
    }
    lines.push(line);
    return lines;
  };
  const lines = text.split("\n").flatMap((paragraph) => {
    // The narrowest wrap that needs no extra line, so no word is left alone at the end.
    const count = wrap(paragraph, room).length;
    let low = room / count / 2, high = room;
    for (let step = 0; step < 9 && count > 1; step++) {
      const middle = (low + high) / 2;
      if (wrap(paragraph, middle).length > count) low = middle;
      else high = middle;
    }
    return wrap(paragraph, high);
  });
  const step = size * 1.16, edge = size * 0.55;
  canvas.width = width;
  canvas.height = Math.min(1900, Math.round(lines.length * step + edge * 2));
  ready();
  pen.fillStyle = "#fff";
  pen.fillRect(0, 0, canvas.width, canvas.height);
  pen.fillStyle = "#000";
  lines.forEach((line, index) => pen.fillText(line.trimEnd(), width / 2, edge + step * (index + 0.5) + size * 0.04));
  return canvas.toDataURL("image/png");
}

// ---------------------------------------------------------------- recipe, preview and making

function recipe(size) {
  const still = state.still, shape = still || state.source;
  const longest = Math.max(shape.width, shape.height);
  const ratio = still ? size / longest : Math.min(1, size / longest);
  return {
    parts: still ? [] : parts.map((p) => ({ ...p, speed: SPEEDS[p.speed] })),
    length: Number($("stillLength").value),
    size,
    fps: Number($("gifFps").value),
    limit: Number(document.querySelector("[name=gifLimit]:checked").value),
    opening: $("opening").value || "none",
    forever: Boolean($("forever").value),
    bar: drawCaption(Math.max(2, Math.round((shape.width * ratio) / 2) * 2)),
    barAt: document.querySelector("[name=barAt]:checked").value,
  };
}

let sketchTimer = 0, sketchRun = 0;
function sketch() {
  $("stillLengthText").textContent = `${Number($("stillLength").value).toFixed(1)} s`;
  clearTimeout(sketchTimer);
  sketchTimer = setTimeout(async () => {
    if ($("gif").hidden || state.job) { stale = true; return; }  // Catches up later.
    const run = ++sketchRun;
    $("gifPreviewTag").textContent = "Updating preview…";
    let problem = "";
    try {
      const answer = await fetch("/api/gif/preview", { method: "POST", body: JSON.stringify(recipe(320)) });
      if (run !== sketchRun) return;
      if (answer.status === 409) { stale = true; return; }  // Making the GIF took over.
      if (answer.ok) {
        const old = $("gifPreview").src;
        $("gifPreview").src = URL.createObjectURL(await answer.blob());
        $("gifPreview").hidden = false;
        if (old) URL.revokeObjectURL(old);
      } else problem = (await answer.json()).error;
    } catch { problem = "The preview stopped. Change a setting to try again."; }
    if (run !== sketchRun) return;
    $("gifPreviewTag").textContent = "GIF preview";
    $("gifProblem").hidden = !problem;
    $("gifProblem").textContent = problem;
  }, 350);
}
for (const control of document.querySelectorAll("#gif .settings input, #gif .settings select, #caption")) {
  control.addEventListener(control.matches("textarea, [type=range]") ? "input" : "change", sketch);
}

$("makeGif").onclick = () => {
  gifVideo.pause();
  act("/api/gif/export", recipe(Number($("gifSize").value)));
};

$("useVideo").onclick = () => act("/api/gif/close-picture");

let gifResizing = 0;
window.addEventListener("resize", () => {
  clearTimeout(gifResizing);
  gifResizing = setTimeout(() => {
    if ($("gif").hidden || state.still || !state.source) return;
    drawFilm(state.source, $("gifWhole"));
    setView(view.start, viewLength());
  }, 300);
});

let shownGifs = "";
function drawGifResults() {
  const key = (state.gifs || []).map((r) => r.id).join();
  $("gifResults").hidden = !key;
  if (key === shownGifs) return;
  shownGifs = key;
  $("gifResults").replaceChildren(...state.gifs.map((result) => {
    const note = result.shrunk ? ", made smaller to fit" : result.size >= 20e6 ? ", too big for Discord's 20 MB" : "";
    return resultRow(result, `${fileSize(result.size)}, ${result.width}×${result.height}, ${result.duration.toFixed(1)} s${note}`);
  }));
}

loadFormats();
listen();
// Clicking the video or the preview opens another one, as on the Video tab.
$("panes").addEventListener("click", chooseFile);
