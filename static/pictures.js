"use strict";
// The Images tab. Shares its helpers and the live state with app.js.

let formats = { targets: [], opens: [] };
let picked = "";           // Id of the picture on show.
let shownPreview = "";     // Which previews are on show, so they only reload when needed.
let showResult = false;    // Compare with the converted file, until a setting changes.
let spot = { x: 0.5, y: 0.5 };  // Middle of the close-up, as shares of the picture.
const CLOSE = 360;         // Pixels of the original that a close-up shows, along its longer side.

const fileSize = (bytes) =>
  bytes < 1e6 ? `${Math.max(1, Math.round(bytes / 1000))} KB` : `${(bytes / 1e6).toFixed(1)} MB`;

function isPicture(file) {
  const ext = file.name.slice(file.name.lastIndexOf(".")).toLowerCase();
  return file.type.startsWith("image/") || formats.opens.includes(ext);
}

async function loadFormats() {
  if (formats.targets.length) return;
  const answer = await fetch("/formats").catch(() => null);
  if (!answer) return;
  const found = await answer.json();
  if (!answer.ok) { localError = found.error; return drawNotice(); }
  formats = found;
  const group = (label, common) => {
    const box = document.createElement("optgroup");
    box.label = label;
    box.append(...formats.targets.filter((t) => t.common === common).map((t) => new Option(t.name, t.id)));
    return box;
  };
  $("to").replaceChildren(group("Everyday", true), group("Other", false));
  if (!formats.ai) {
    for (const option of $("method").options) option.disabled = option.value !== "stretch";
    $("method").value = "stretch";
  }
  drawPictureSettings();
}

function openTab(name) {
  if (tab === name) return;
  tab = name;
  for (const [id, own] of [["tabVideo", "video"], ["tabGif", "gif"], ["tabImages", "images"]]) {
    if (own === name) $(id).setAttribute("aria-current", "page");
    else $(id).removeAttribute("aria-current");
  }
  video.pause();
  $("gifVideo").pause();
  goingBack = false;
  if (name !== "video") loadFormats();
  if (name === "gif") loadOpenings();
  draw();
  if (name === "video" && state.source && !$("editor").hidden) {
    drawTrim();
    if (!$("film").childElementCount) drawFilm(state.source);
  }
}
$("tabVideo").onclick = () => openTab("video");
$("tabGif").onclick = () => openTab("gif");
$("tabImages").onclick = () => openTab("images");

// ---------------------------------------------------------------- settings

const wish = () => ({
  noise: $("noise").checked, colour: $("colour").checked, sharpen: $("sharpen").checked, enlarge: Number($("enlarge").value),
  method: $("method").value,
});
const usesAI = () => wish().enlarge > 1 && wish().method !== "stretch";
const wishes = () => { const w = wish(); return w.noise || w.colour || w.sharpen || w.enlarge > 1; };

function drawPictureSettings() {
  const target = formats.targets.find((t) => t.id === $("to").value);
  if (!target) return;
  $("toNote").textContent = target.note;
  $("levelRow").hidden = !target.lossy;
  $("methodRow").hidden = $("methodNote").hidden = wish().enlarge === 1;
  $("methodNote").textContent = usesAI() ? "Redraws fine detail. Small text can come out wrong."
    : formats.ai ? "Quick, but adds no detail." : "This PC can't run the AI upscaler.";
}

for (const control of document.querySelectorAll("#pictures .settings input, #pictures .settings select")) {
  control.addEventListener("change", () => {
    showResult = false;
    drawPictureSettings();
    drawPictures();
  });
}

$("convert").onclick = async () => {
  const limit = Number(document.querySelector("[name=pictureLimit]:checked").value);
  if (await act("/api/pictures/convert", { to: $("to").value, level: Number($("level").value), limit, ...wish() })) showResult = true;
};

// ---------------------------------------------------------------- drawing

function drawPictures() {
  const all = state.pictures || [];
  const open = tab === "images";
  $("picturesStart").hidden = !open || (all.length > 0 && !goingBack);
  $("pictures").hidden = !open || !all.length || goingBack;
  for (const button of document.querySelectorAll("[data-add-pictures]")) button.disabled = Boolean(state.job);
  if (!open || !all.length) { if (!all.length) picked = shownPreview = ""; return; }

  if (!all.some((p) => p.id === picked)) picked = all[0].id;
  $("convert").hidden = Boolean(state.job);
  $("convert").textContent = all.length > 1 ? `Convert ${all.length} images` : "Convert";
  $("clearPictures").disabled = Boolean(state.job);
  const done = all.filter((p) => p.result);
  $("copyPictures").hidden = $("revealPictures").hidden = !done.length || Boolean(state.job);
  if (!$("copyPictures").dataset.busy) $("copyPictures").textContent = "Copy";
  drawList(all);
  drawCompare(all.find((p) => p.id === picked));
}

let shownList = "";
function drawList(all) {
  const key = JSON.stringify([all, picked]);
  if (key === shownList) return;
  shownList = key;
  const list = $("pictureList"), rows = new Map([...list.children].map((row) => [row.dataset.id, row]));
  list.replaceChildren(...all.map((picture) => {
    let row = rows.get(picture.id);
    if (!row) {
      row = document.createElement("li");
      row.dataset.id = picture.id;
      row.innerHTML = `<button class="pick"><img alt=""><span><b></b><small></small></span><span class="out"><b></b><small></small></span></button>
        <button class="quiet remove">Remove</button>`;
      row.querySelector("img").src = `/picture/${picture.id}/thumb`;
      row.querySelector(".pick").onclick = () => { picked = picture.id; drawPictures(); };
      row.querySelector(".remove").onclick = () => act("/api/pictures/remove", { id: picture.id });
    }
    row.querySelector(".pick").setAttribute("aria-pressed", picture.id === picked);
    const [from, out] = row.querySelectorAll("span");
    const count = picture.frames > 1 ? `, ${picture.frames} ${picture.moves ? "frames" : "pages"}` : "";
    from.querySelector("b").textContent = picture.name;
    from.querySelector("small").textContent = `${picture.kind}, ${picture.width}×${picture.height}, ${fileSize(picture.size)}${count}`;
    out.classList.toggle("bad", Boolean(picture.error));
    out.querySelector("b").textContent = picture.error ? "Not converted" : picture.result?.name || "";
    out.querySelector("small").textContent = picture.error || (picture.result ? describeResult(picture) : "");
    out.title = picture.error || "";
    return row;
  }));
}

function describeResult(picture) {
  const r = picture.result;
  const notes = [];
  if (r.shrunk) notes.push("made smaller to fit");
  else if (r.lowered) notes.push("quality eased to fit");
  if (r.stilled) notes.push("first frame only");
  if (r.untouched) notes.push("moving, so not enhanced");
  if (r.size >= 20e6) notes.push("too big for Discord's 20 MB");
  return `${r.width}×${r.height}, ${fileSize(r.size)}` + (notes.length ? ` (${notes.join(", ")})` : "");
}

function drawCompare(picture) {
  const result = showResult && picture.result;
  const query = new URLSearchParams(Object.entries(wish()).map(([k, v]) => [k, typeof v === "string" ? v : Number(v)]));
  const part = drawSpot(picture);
  const before = `/picture/${picture.id}/before${part && `?part=${part}`}`;
  const after = result ? `/picture/${picture.id}/result?name=${encodeURIComponent(result.name)}${part && `&part=${part}`}`
    : wishes() && !picture.moves ? `/picture/${picture.id}/after?${query}${part && `&part=${part}`}` : "";
  if (before + after === shownPreview) return;
  const samePicture = shownPreview === before || shownPreview.startsWith(before + "/picture/");
  shownPreview = before + after;
  if (!samePicture) { $("before").src = before; $("after").hidden = true; }
  $("afterTag").textContent = result ? "Converted" : "After";
  const compare = (on) => {
    for (const id of ["after", "beforeTag", "afterTag", "divider", "slide"]) $(id).hidden = !on;
  };
  if (!after) { $("previewBusy").hidden = true; return compare(false); }

  // Load it out of sight first, so the old one stays until the new one is ready.
  const wanted = shownPreview, image = new Image();
  if (!samePicture) compare(false);
  $("previewBusy").hidden = false;
  image.onload = () => {
    if (wanted !== shownPreview) return;
    $("after").src = after;
    $("previewBusy").hidden = true;
    compare(true);
  };
  image.onerror = async () => {
    if (wanted !== shownPreview) return;
    $("previewBusy").hidden = true;
    compare(false);
    const answer = await fetch(after).catch(() => null);
    if (wanted !== shownPreview || !answer || answer.ok) return;
    localError = (await answer.json()).error;
    drawNotice();
  };
  image.src = after;
}

/** The little map that picks what the close-up shows. Returns that part, or "" for the whole picture. */
function drawSpot(picture) {
  const share = CLOSE / Math.max(picture.width, picture.height);
  const close = usesAI() && !picture.moves && share < 0.8;
  $("spot").hidden = !close;
  if (!close) return "";
  const map = $("spot").querySelector("img"), thumb = `/picture/${picture.id}/thumb`;
  if (!map.src.endsWith(thumb)) map.src = thumb;
  const from = (middle) => Math.min(1 - share, Math.max(0, middle - share / 2));
  const [x, y] = [from(spot.x), from(spot.y)];
  const box = $("spot").querySelector("i").style;
  box.left = `${x * 100}%`; box.top = `${y * 100}%`;
  box.width = box.height = `${share * 100}%`;
  return [x, y, x + share, y + share].map((v) => v.toFixed(4)).join();
}
function moveSpot(event) {
  const area = $("spot").getBoundingClientRect();
  spot = { x: (event.clientX - area.left) / area.width, y: (event.clientY - area.top) / area.height };
  drawSpot(state.pictures.find((p) => p.id === picked));
}
$("spot").onpointerdown = (event) => { $("spot").setPointerCapture(event.pointerId); moveSpot(event); };
$("spot").onpointermove = (event) => { if (event.buttons) moveSpot(event); };
$("spot").onpointerup = () => drawPictures();
$("spot").onkeydown = (event) => {
  const step = { ArrowLeft: [-0.1, 0], ArrowRight: [0.1, 0], ArrowUp: [0, -0.1], ArrowDown: [0, 0.1] }[event.key];
  if (!step) return;
  event.preventDefault();
  spot = { x: Math.min(1, Math.max(0, spot.x + step[0])), y: Math.min(1, Math.max(0, spot.y + step[1])) };
  drawPictures();
};
$("slide").oninput = () => $("compare").style.setProperty("--cut", `${$("slide").value}%`);

// ---------------------------------------------------------------- adding and using

for (const button of document.querySelectorAll("[data-add-pictures]")) {
  button.onclick = () => act("/api/pictures/browse");
}
$("clearPictures").onclick = () => act("/api/pictures/remove", { all: true });
$("revealPictures").onclick = () => act("/api/pictures/reveal");
$("copyPictures").onclick = async () => {
  const button = $("copyPictures"), count = state.pictures.filter((p) => p.result).length;
  button.dataset.busy = "1";
  button.textContent = "Copying…";
  const done = await act("/api/pictures/copy");
  button.textContent = done ? (count > 10 ? "Copied. Discord takes 10 at a time" : "Copied, now paste it") : "Copy";
  setTimeout(() => { delete button.dataset.busy; drawPictures(); }, done ? 6000 : 0);
};

async function addDropped(files) {
  openTab("images");
  await loadFormats();
  const failed = [];
  localError = "";
  for (const file of files) {
    try {
      const answer = await fetch(`/api/pictures/upload?name=${encodeURIComponent(file.name)}`, { method: "POST", body: file });
      if (!answer.ok) throw new Error((await answer.json()).error);
    } catch (problem) {
      failed.push(problem.message);
    }
  }
  if (failed.length) {
    localError = failed.slice(0, 3).join(" ") + (failed.length > 3 ? ` And ${failed.length - 3} more.` : "");
    drawNotice();
  }
}
