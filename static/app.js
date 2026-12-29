"use strict";

const $ = (id) => document.getElementById(id);
const video = $("video");

let state = {};          // What the server last told us.
let plan = null;         // How the current selection would be encoded.
let sel = { start: 0, end: 0 };
let shownSource = "";    // Source the editor is set up for.
let shownVideo = "";     // URL the player is showing.
let crop = null;         // The part of the frame to keep: { x, y, w, h } as shares of it.
let watching = "";       // Id of the finished clip being watched, if any.
let goingBack = false;   // On the start screen with a video still open.
let lastLink = "";
let localError = "";
let tab = "video";       // Or "gif" (see gif.js) or "images" (see pictures.js).
let shownStill = "";
let shownPost = "";      // The post on show with several things to choose from.
let shownError = "";
let seenShown = null;    // How often the server has asked for the Images tab.
let pictureCount = 0;

// ---------------------------------------------------------------- helpers

function clock(seconds, tenths = false) {
  const unit = tenths ? 10 : 1;
  const total = Math.floor(Math.max(0, seconds) * unit + 1e-6);
  const whole = Math.floor(total / unit);
  const h = Math.floor(whole / 3600), m = Math.floor(whole / 60) % 60, s = whole % 60;
  const text = (h ? `${h}:${String(m).padStart(2, "0")}` : `${m}`) + `:${String(s).padStart(2, "0")}`;
  return tenths ? `${text}.${total % unit}` : text;
}

/** Reads 83, 83.5, 1:23.5 or 1:02:03. Returns null when it isn't a time. */
function readClock(text) {
  const parts = text.trim().split(":");
  if (parts.length > 3 || parts.some((p) => !/^\d+(\.\d+)?$/.test(p))) return null;
  return parts.reduce((sum, p) => sum * 60 + Number(p), 0);
}

const megabytes = (bytes) => (bytes / 1e6).toFixed(1);
const clamp = (value, low, high) => Math.min(high, Math.max(low, value));

async function post(path, data = {}) {
  let answer;
  try {
    answer = await fetch(path, { method: "POST", body: JSON.stringify(data) });
  } catch {
    throw new Error("Quickslop has stopped. Open it again to continue.");
  }
  const result = await answer.json().catch(() => ({ error: "Unexpected answer." }));
  if (!answer.ok) throw new Error(result.error);
  return result;
}

/** Runs an action from a button and shows whatever goes wrong. */
async function act(path, data) {
  try {
    localError = "";
    const result = await post(path, data);
    drawNotice();
    return result;
  } catch (problem) {
    localError = problem.message;
    drawNotice();
    return null;
  }
}

// ---------------------------------------------------------------- live state

let silence = 0;
function listen() {
  const events = new EventSource("/events");
  events.onmessage = (event) => {
    clearTimeout(silence);
    silence = 0;
    if (localError.startsWith("Quickslop has stopped")) localError = "";
    state = JSON.parse(event.data);
    draw();
  };
  events.onerror = () => {
    silence ||= setTimeout(() => {
      localError = "Quickslop has stopped. Open it again to continue.";
      drawNotice();
    }, 4000);
    if (events.readyState === EventSource.CLOSED) setTimeout(listen, 2000);
  };
}

function draw() {
  const source = state.source;
  if (source && source.id !== shownSource) setUpSource(source);
  if (state.shown !== seenShown) {
    const turn = seenShown !== null;
    seenShown = state.shown;
    if (turn) { goingBack = false; openTab("images"); }  // Pictures from a link have arrived.
  }
  if (state.link) goingBack = true;  // A long link is waiting to hear which part to get.
  if (state.post && state.post.id !== shownPost) goingBack = true;
  shownPost = state.post?.id || "";
  if (state.error?.kind === "sign-in" && state.error.message !== shownError) goingBack = true;  // The choices are there.
  shownError = state.error?.message || "";
  const count = state.pictures?.length || 0;
  if (tab === "images" && count > pictureCount) goingBack = false;
  pictureCount = count;
  if (state.still && state.still.id !== shownStill) { shownStill = state.still.id; goingBack = false; }
  const subject = tab === "gif" ? state.still || source : source;
  const working = Boolean(subject) && !goingBack && tab !== "images";
  const editing = working && tab === "video";
  $("editor").hidden = !editing;
  $("gif").hidden = !working || tab !== "gif";
  $("start").hidden = working || tab === "images";
  $("startTitle").textContent = tab === "gif" ? "Make a GIF from a video or picture" : "Fit a video under 20\u00a0MB";
  $("browse").textContent = tab === "gif" ? "Choose a video or picture" : "Choose a video on this PC";
  $("sourceName").textContent = working ? subject.title : "";
  $("openAnother").hidden = tab === "images" ? !count : !subject;
  $("openAnother").textContent = goingBack ? "Go back" : tab === "images" ? "Add from a link" : "Open another";
  const home = $(tab === "images" ? "picturesStart" : "start");
  if ($("linkForm").parentElement !== home) home.querySelector("h1").after($("linkForm"));
  $("useVideo").hidden = !(tab === "gif" && state.still && source);
  if (!editing) document.body.dataset.tier = "sharp";

  drawNotice();
  drawSignIn();
  drawJob();
  drawLink();
  drawPost();
  drawPictures();
  drawGif(working && tab === "gif");
  if (editing) {
    drawPlayer();
    drawResults();
    askForPlan();
  }
}

function drawNotice() {
  const message = localError || state.error?.message || "";
  $("notice").hidden = !message;
  $("noticeText").textContent = message;
}

const SITES = {  // Same places as in links.py.
  youtube: ["YouTube", "youtube.com", "youtu.be", "youtube-nocookie.com"],
  x: ["X", "x.com", "twitter.com", "fxtwitter.com", "vxtwitter.com", "fixupx.com", "fixvx.com"],
  reddit: ["Reddit", "reddit.com", "redd.it", "redditmedia.com", "rxddit.com", "vxreddit.com"],
};
/** youtube, x or reddit, "" for anywhere else, or null when it isn't a link. */
function siteOf(text) {
  let host;
  try { host = new URL(text.trim()).hostname.toLowerCase(); } catch { return null; }
  const fits = ([, ...places]) => places.some((place) => host === place || host.endsWith(`.${place}`));
  return Object.keys(SITES).find((site) => fits(SITES[site])) || "";
}
/** The site that the sign-in list is about. */
function signInSite() {
  if (state.error?.kind === "sign-in" && siteOf(lastLink)) return siteOf(lastLink);
  return siteOf($("link").value) ?? "youtube";
}
function signInHint(site, how) {
  const name = SITES[site][0];
  if (!how) return site === "reddit" ? "Reddit asks for this on every post." : `Only needed when ${name} asks for it.`;
  if (how === "firefox") return `Uses the ${name} account you're signed in to in Firefox, until you close Quickslop.`;
  if (how === "file") return "Used until you close Quickslop. That file works like a password, so don't share it.";
  return `Uses the ${name} account you signed in with in Quickslop's own window, until you close Quickslop.`;
}
function drawSavedSignIns() {
  const box = $("savedSignIns"), saved = state.savedSignIns || [];
  box.hidden = !saved.length;
  box.querySelector("ul").replaceChildren(...saved.map(({ id, name, sites }) => {
    const item = document.createElement("li"), button = document.createElement("button");
    button.type = "button";
    button.className = "quiet";
    button.textContent = "Delete";
    button.setAttribute("aria-label", `Delete the ${name} sign-in`);
    button.disabled = Boolean(state.job);
    button.onclick = () => { button.disabled = true; act("/api/delete-sign-in", { browser: id }); };
    item.append(sites.length ? `${name} (${sites.join(", ")})` : name, button);
    return item;
  }));
}
function drawSignIn() {
  const list = $("signInWith"), browsers = state.browsers || [];
  if (list.options.length !== browsers.length + 2) {
    list.replaceChildren(new Option("Nothing, stay signed out", ""), ...browsers.map((b) => new Option(b.name, b.id)), new Option("A cookies.txt file", "file"));
  }
  const site = signInSite();
  $("signIn").hidden = $("signInHint").hidden = !site;
  if (!site) return drawSavedSignIns();
  $("signInLabel").textContent = `Sign in to ${SITES[site][0]} with`;
  if (state.job?.kind !== "sign-in") list.value = state.signIns[site] || "";
  list.disabled = Boolean(state.job);
  list.parentElement.classList.toggle("asked", state.error?.kind === "sign-in");
  drawSavedSignIns();
  $("signInHint").textContent = signInHint(site, list.value);
}

function drawJob() {
  const job = state.job;
  const editing = !$("editor").hidden;
  for (const box of document.querySelectorAll("[data-job]")) {
    box.hidden = !job;
    if (!job) { box.replaceChildren(); continue; }
    if (!box.firstChild) {
      box.innerHTML = `<div class="job-line"><span></span><button class="quiet" type="button">Cancel</button></div>
        <div class="meter" role="progressbar" aria-valuemin="0" aria-valuemax="100"><i></i></div>`;
      box.querySelector("button").onclick = () => act("/api/cancel");
    }
    const known = job.progress !== null;
    const percent = known ? Math.floor(job.progress * 100) : 0;
    box.querySelector("span").textContent = known ? `${job.label}, ${percent}%` : `${job.label}…`;
    const meter = box.querySelector(".meter");
    meter.classList.toggle("waiting", !known);
    meter.setAttribute("aria-label", job.label);
    if (known) meter.setAttribute("aria-valuenow", percent); else meter.removeAttribute("aria-valuenow");
    meter.firstElementChild.style.width = `${percent}%`;
  }
  for (const control of document.querySelectorAll("#linkForm button, #browse, #sectionForm button, #post button")) {
    control.disabled = Boolean(job);
  }
  if (editing) drawButtons();
}

let shownLink = "";
function drawLink() {
  const link = state.link;
  $("sectionForm").hidden = !link || Boolean(state.job);
  if (!link || link.title + link.duration === shownLink) return;
  shownLink = link.title + link.duration;
  $("sectionTitle").textContent = link.title;
  $("sectionText").textContent = `This one is ${clock(link.duration)} long. Download just the part you want to send.`;
  $("sectionStart").value = clock(link.start);
  $("sectionEnd").value = clock(Math.min(link.duration, link.start + 300));
}

/** A post with several things in it: choose what to open. */
function drawPost() {
  const post = state.post, box = $("post");
  box.hidden = !post || tab === "images";
  if (!post || box.dataset.id === post.id) return;
  box.dataset.id = post.id;
  const names = { video: "Video", gif: "GIF", picture: "Picture" };
  const pictures = post.items.filter((item) => item.kind === "picture").length;
  $("postTitle").textContent = post.title;
  $("postText").textContent = `This post has ${post.items.length} things in it. Choose one to open.`;
  $("postPictures").hidden = pictures < 2;
  $("postItems").replaceChildren(...post.items.map((item, number) => {
    const row = document.createElement("li"), button = document.createElement("button"), image = new Image(), text = document.createElement("span");
    button.type = "button";
    button.className = "quiet";
    image.alt = "";
    image.onerror = () => image.remove();
    image.src = `/post/${post.id}/${number}`;
    text.textContent = `${names[item.kind]} ${number + 1}` + (item.duration ? `, ${clock(item.duration)}` : "");
    button.append(image, text);
    button.onclick = () => act("/api/post/open", { number, place: tab });
    row.append(button);
    return row;
  }));
}
$("postPictures").onclick = () => act("/api/post/open", { pictures: true, place: tab });

// ---------------------------------------------------------------- editor

function setUpSource(source) {
  shownSource = source.id;
  goingBack = false;
  watching = "";
  plan = null;
  sel = { start: 0, end: source.duration };

  crop = null;
  $("crop").value = "";
  $("height").value = "0";
  fillSize();
  fillHeights();

  let full = source.fps;
  while (full > 61) full /= 2;
  if (source.fps > 61 && full < 45) full = 60;
  $("fps").replaceChildren(
    new Option("Automatic", "auto"),
    new Option(`${Math.round(full)} fps`, "full"),
    new Option(`${Math.round(full / 2)} fps`, "half"),
  );
  $("fpsRow").hidden = full <= 40;

  const tracks = source.audio_tracks;
  $("sound").replaceChildren(
    new Option(tracks > 1 ? "First track" : "Keep", "keep"),
    ...(tracks > 1 ? [new Option(`Mix all ${tracks} tracks`, "mix")] : []),
    new Option("Remove", "mute"),
  );
  $("soundRow").hidden = !tracks;

  // The timeline measures itself, so it has to be on screen while it's drawn.
  if (tab === "video") { $("editor").hidden = false; $("start").hidden = true; }
  drawFilm(source);
  drawTrim();
}

/** Pixels of the original that are kept, after any cropping. */
function keptSize() {
  const { width, height } = state.source;
  return crop ? [Math.round(width * crop.w), Math.round(height * crop.h)] : [width, height];
}

/** Exact sizes start from what the video has now. */
function fillSize() {
  const kept = keptSize(), ratio = Math.min(1, 4096 / Math.max(...kept));
  [$("sizeWidth").value, $("sizeHeight").value] = kept.map((side) => Math.max(16, Math.round((side * ratio) / 2) * 2));
}

/** The resolutions on offer depend on how much is left after cropping. */
function fillHeights() {
  const before = $("height").value || "0";
  const short = Math.min(...keptSize()), standard = [2160, 1440, 1080, 720, 480, 360];
  // The first choice is the original size, even an odd one such as 900p.
  const original = standard.filter((h) => h >= short).at(-1) || 2160;
  const kept = [
    new Option("Automatic", 0),
    new Option(`${Math.min(short, 2160)}p`, original),
    ...standard.filter((h) => h < short && h !== original).map((h) => new Option(`${h}p`, h)),
    new Option("Custom size", "own"),
  ];
  $("height").replaceChildren(...kept);
  $("height").value = kept.some((option) => option.value === before) ? before : "0";
}

function drawPlayer() {
  const url = watching
    ? `/result/${watching}`
    : `/media/${state.source.id}?converted=${Number(state.source.converted)}`;
  $("watching").hidden = !watching;
  drawCrop();
  video.controls = Boolean(watching);
  if (url === shownVideo) return;
  shownVideo = url;
  video.src = url;
  if (watching) video.play().catch(() => {});
  else video.currentTime = sel.start;
}

function previewFailed() {
  if (!watching && state.source && !state.source.converted) act("/api/preview");
}
video.addEventListener("error", () => { if (video.error?.code >= 3) previewFailed(); });
video.addEventListener("loadedmetadata", () => { if (!video.videoWidth) previewFailed(); });

async function drawFilm(source, film = $("film"), from = 0, to = source.duration) {
  const run = film.run = (film.run || 0) + 1;
  if (!film.clientWidth) return;  // Hidden. Drawn when the Video tab opens.
  film.replaceChildren();
  const ratio = clamp(source.width / source.height, 0.5, 2.4);
  const count = clamp(Math.round(film.clientWidth / (film.clientHeight * ratio)), 4, 24);
  const images = Array.from({ length: count }, () => {
    const image = new Image();
    image.alt = "";
    film.append(image);
    return image;
  });
  // Two at a time, so the player never waits behind thumbnails.
  let next = 0;
  const worker = async () => {
    while (next < count && run === film.run) {
      const index = next++, image = images[index];
      image.src = `/thumb/${source.id}/${(from + ((index + 0.5) * (to - from)) / count).toFixed(2)}`;
      await image.decode().then(() => image.classList.add("ready"), () => {});
    }
  };
  worker();
  worker();
}

const TIERS = {
  sharp: ["Sharp", "Close to how it looks on your screen."],
  good: ["Good", "Clear, with slightly softer detail."],
  fair: ["Watchable", "Easy to follow, but small text goes soft."],
  rough: ["Rough", "You can follow it, but small text and fast moments are blurry."],
  bad: ["Too long", ""],
};

/** Holds on to the last sensible number while someone is still typing. */
function numberIn(id) {
  const field = $(id);
  if (field.value !== "" && field.checkValidity()) field.dataset.last = field.value;
  return Number(field.dataset.last || field.defaultValue);
}

function settings() {
  const limit = document.querySelector("[name=limit]:checked").value, own = $("height").value === "own";
  return {
    limit: limit === "own" ? numberIn("ownLimit") : Number(limit),
    height: own ? 0 : Number($("height").value),
    size: own ? [numberIn("sizeWidth"), numberIn("sizeHeight")] : null,
    crop: crop && [crop.x, crop.y, crop.w, crop.h],
    fps: $("fpsRow").hidden ? "auto" : $("fps").value,
    sound: $("soundRow").hidden ? "keep" : $("sound").value,
  };
}

let planning = false, planAgain = false;
async function askForPlan() {
  if (planning) { planAgain = true; return; }
  planning = true;
  do {
    planAgain = false;
    try {
      plan = await post("/api/plan", { ...sel, ...settings() });
      drawPlan();
    } catch (problem) {
      localError = problem.message;
      drawNotice();
    }
  } while (planAgain);
  planning = false;
}

/** 720p for the usual shapes, or the exact size once someone has changed it. */
const sizeText = (it, exact) => (exact ? `${it.width}×${it.height}` : `${it.short}p`);

function drawPlan() {
  const { limit, size, crop: cut } = settings();
  document.body.dataset.tier = plan.tier;
  let [name, advice] = TIERS[plan.tier];
  let detail = `${sizeText(plan, size || cut)}, ${Math.round(plan.fps)} fps, about ${megabytes(plan.estimate)} of ${limit} MB`;
  if (plan.copy) {
    name = "Already fits";
    advice = "The original is small enough, so it's copied without losing any quality.";
    detail = `${plan.short}p, ${Math.round(plan.fps)} fps, ${megabytes(state.source.size)} of ${limit} MB`;
  } else if (!plan.fits) {
    detail = `${clock(plan.length)} won't fit in ${limit} MB`;
    advice = `Trim it to ${clock(plan.longest)} or less, or pick a resolution yourself to keep it all.`;
  } else if (plan.tier === "bad") {
    name = "Very blurry";
    advice = "Pick a lower resolution, or trim it shorter.";
  }
  if (!state.source.measured && !plan.copy) advice = "Checking how much this video moves…";
  $("tier").textContent = name;
  $("detail").textContent = detail;
  $("advice").textContent = advice;
  drawSettings();
  drawButtons();
  drawRuler();
}

function drawButtons() {
  const busy = Boolean(state.job);
  const fits = !plan || plan.fits;
  $("export").hidden = busy || !fits;
  $("export").disabled = !plan;
  $("fixLength").hidden = busy || fits;
  if (plan && !fits) $("fixLength").textContent = `Trim to ${clock(plan.longest)}`;
}

function drawTrim() {
  const total = state.source.duration;
  const left = `${(sel.start / total) * 100}%`, right = `${(sel.end / total) * 100}%`;
  $("handleStart").style.left = $("window").style.left = $("shadeLeft").style.width = left;
  $("handleEnd").style.left = right;
  $("window").style.width = `${((sel.end - sel.start) / total) * 100}%`;
  $("shadeRight").style.width = `${(1 - sel.end / total) * 100}%`;
  for (const [id, value] of [["handleStart", sel.start], ["handleEnd", sel.end]]) {
    $(id).setAttribute("aria-valuemin", 0);
    $(id).setAttribute("aria-valuemax", total.toFixed(1));
    $(id).setAttribute("aria-valuenow", value.toFixed(1));
    $(id).setAttribute("aria-valuetext", clock(value, true));
  }
  if (document.activeElement !== $("startTime")) $("startTime").value = clock(sel.start, true);
  if (document.activeElement !== $("endTime")) $("endTime").value = clock(sel.end, true);
  $("length").textContent = clock(sel.end - sel.start, true);
  if (plan) drawRuler();
}

/** Bands from the clip's start, showing how long it can get before quality drops. */
function drawRuler() {
  const total = state.source.duration, width = $("ruler").clientWidth;
  const steps = [];
  for (const step of plan.ladder) {
    const last = steps.at(-1);
    if (last && last.label === step.label && last.tier === step.tier) { last.until = Math.max(last.until, step.until); continue; }
    if (!last || step.until > last.until) steps.push({ ...step });
  }
  steps.push({ tier: "bad", label: "Too long", until: Infinity });

  const bands = [];
  let from = sel.start;
  for (const step of steps) {
    const to = Math.min(total, sel.start + step.until);
    if (to - from < 0.05) break;
    const pixels = ((to - from) / total) * width;
    const band = document.createElement("button");
    band.type = "button";
    band.className = "band";
    band.dataset.tier = step.tier;
    band.style.left = `${(from / total) * 100}%`;
    band.style.width = `calc(${((to - from) / total) * 100}% - 2px)`;
    const reach = clock(to - sel.start);
    if (step.until === Infinity) {
      band.disabled = true;
      band.textContent = pixels > 64 ? step.label : "";
    } else {
      const text = `${step.label} up to ${reach}`;
      band.textContent = pixels > 128 ? text : pixels > 58 ? step.label : "";
      band.title = `Trim to ${reach} for ${step.label}`;
      band.setAttribute("aria-label", band.title);
      band.onclick = () => select(sel.start, to);
    }
    bands.push(band);
    from = to;
  }
  $("ruler").replaceChildren(...bands);
}

function select(start, end) {
  const total = state.source.duration, least = Math.min(0.5, total);
  start = clamp(start, 0, total - least);
  sel = { start, end: clamp(end, start + least, total) };
  drawTrim();
  askForPlan();
}

function seek(time) {
  if (watching) return;
  video.currentTime = clamp(time, 0, state.source.duration);
  drawPlayhead();
}

// ---- dragging

$("track").addEventListener("pointerdown", (event) => {
  if (event.button) return;
  event.preventDefault();
  stopWatching();
  const track = $("track"), box = track.getBoundingClientRect(), total = state.source.duration;
  const timeAt = (x) => clamp((x - box.left) / box.width, 0, 1) * total;
  const target = event.target.id, origin = { ...sel }, startX = event.clientX;
  const moving = target === "window" && sel.end - sel.start < total - 0.1;
  let moved = false;
  if (target.startsWith("handle")) event.target.focus({ preventScroll: true });
  track.setPointerCapture(event.pointerId);
  video.pause();

  const move = (e) => {
    if (!moved && Math.abs(e.clientX - startX) < 3) return;
    moved = true;
    const shift = ((e.clientX - startX) / box.width) * total;
    if (target === "handleStart") {
      select(Math.min(origin.start + shift, sel.end - 0.5), sel.end);
      seek(sel.start);
    } else if (target === "handleEnd") {
      select(sel.start, origin.end + shift);
      seek(sel.end);
    } else if (moving) {
      const length = origin.end - origin.start;
      const start = clamp(origin.start + shift, 0, total - length);
      select(start, start + length);
      seek(sel.start);
    } else {
      seek(timeAt(e.clientX));
    }
  };
  const up = (e) => {
    if (!moved && !target.startsWith("handle")) seek(timeAt(e.clientX));
    track.removeEventListener("pointermove", move);
    track.removeEventListener("pointerup", up);
    track.removeEventListener("pointercancel", up);
  };
  track.addEventListener("pointermove", move);
  track.addEventListener("pointerup", up);
  track.addEventListener("pointercancel", up);
});

for (const id of ["handleStart", "handleEnd"]) {
  $(id).addEventListener("keydown", (event) => {
    const step = { ArrowLeft: -1, ArrowDown: -1, ArrowRight: 1, ArrowUp: 1 }[event.key];
    if (!step) return;
    event.preventDefault();
    event.stopPropagation();
    const by = step * (event.shiftKey ? 5 : 0.1);
    if (id === "handleStart") { select(Math.min(sel.start + by, sel.end - 0.5), sel.end); seek(sel.start); }
    else { select(sel.start, sel.end + by); seek(sel.end); }
  });
}

for (const [id, apply] of [
  ["startTime", (t) => select(t, Math.max(sel.end, t + 0.5))],
  ["endTime", (t) => select(Math.min(sel.start, Math.max(0, t - 0.5)), t)],
]) {
  $(id).addEventListener("change", () => {
    const time = readClock($(id).value);
    if (time !== null) { apply(time); seek(id === "startTime" ? sel.start : sel.end); }
    $(id).value = clock(id === "startTime" ? sel.start : sel.end, true);
  });
  $(id).addEventListener("keydown", (event) => { if (event.key === "Enter") $(id).blur(); });
}

$("setStart").onclick = () => select(video.currentTime, Math.max(sel.end, video.currentTime + 0.5));
$("setEnd").onclick = () => select(Math.min(sel.start, Math.max(0, video.currentTime - 0.5)), video.currentTime);
$("fixLength").onclick = () => {
  const length = Math.floor(plan.longest);
  const start = Math.min(sel.start, state.source.duration - length);
  select(start, start + length);
};

// ---- playing

function togglePlay() {
  if (watching) return;
  if (!video.paused) return video.pause();
  if (video.currentTime < sel.start - 0.05 || video.currentTime >= sel.end - 0.1) video.currentTime = sel.start;
  video.play().catch(() => {});
}
function drawPlayhead() {
  if (!state.source || watching) return;
  $("playhead").style.left = `${(video.currentTime / state.source.duration) * 100}%`;
  $("now").textContent = clock(video.currentTime, true);
}
function follow() {
  if (!watching && !video.paused && video.currentTime >= sel.end) {
    video.pause();
    video.currentTime = sel.end;
  }
  drawPlayhead();
  if (!video.paused) requestAnimationFrame(follow);
}
video.addEventListener("play", () => { $("play").textContent = "Pause"; follow(); });
video.addEventListener("pause", () => { $("play").textContent = "Play"; });
video.addEventListener("seeked", drawPlayhead);
video.addEventListener("click", chooseFile);
$("play").onclick = () => { stopWatching(); togglePlay(); };
$("mute").onclick = () => {
  video.muted = !video.muted;
  $("mute").textContent = video.muted ? "Unmute preview" : "Mute preview";
};
function stopWatching() {
  if (!watching) return;
  watching = "";
  drawPlayer();
}
$("stopWatching").onclick = stopWatching;

document.addEventListener("keydown", (event) => {
  if ($("editor").hidden || watching || event.ctrlKey || event.altKey || event.metaKey) return;
  if (event.target.closest("input, select, button") && event.key !== "i" && event.key !== "o") return;
  if (event.target.matches("input[type=text], input[type=number]") || event.target.id === "cropBox") return;
  const key = event.key.toLowerCase();
  if (key === " ") { event.preventDefault(); togglePlay(); }
  else if (key === "i") $("setStart").click();
  else if (key === "o") $("setEnd").click();
  else if (key === "arrowleft") seek(video.currentTime - (event.shiftKey ? 5 : 1));
  else if (key === "arrowright") seek(video.currentTime + (event.shiftKey ? 5 : 1));
});

// ---------------------------------------------------------------- cropping

/** Where the picture itself sits inside the player, without the black bars. */
function pictureArea() {
  const stage = video.parentElement, { width, height } = state.source;
  const scale = Math.min(stage.clientWidth / width, stage.clientHeight / height);
  return { left: (stage.clientWidth - width * scale) / 2, top: (stage.clientHeight - height * scale) / 2, width: width * scale, height: height * scale };
}

function drawCrop() {
  $("cropFrame").hidden = !crop || Boolean(watching);
  $("cropNote").hidden = !crop;
  if (!crop || !state.source) return;
  const area = pictureArea();
  for (const side in area) $("cropFrame").style[side] = `${area[side]}px`;
  const box = $("cropBox").style;
  box.left = `${crop.x * 100}%`; box.top = `${crop.y * 100}%`;
  box.width = `${crop.w * 100}%`; box.height = `${crop.h * 100}%`;
  $("cropNote").textContent = `Keeps ${keptSize().join("×")} pixels.`;
}
new ResizeObserver(() => { if (state.source) drawCrop(); }).observe(video.parentElement);

/** The chosen shape, as the box's width over its height in shares of the frame. 0 means any shape. */
function cropShape() {
  const [wide, high] = $("crop").value.split(":").map(Number);
  return high ? (wide / high) * (state.source.height / state.source.width) : 0;
}

function setCrop(next) {
  crop = next;
  fillHeights();
  if ($("height").value === "own") keepShape("sizeWidth"); else fillSize();
  drawCrop();
  askForPlan();
}

$("crop").onchange = () => {
  stopWatching();
  if (!$("crop").value) return setCrop(null);
  const shape = cropShape() || 1;
  // As large as this shape goes, except that "any shape" starts a little inside so its handles are easy to grab.
  const most = cropShape() ? 1 : 0.8;
  const w = Math.min(most, most * shape), h = w / shape;
  setCrop({ x: (1 - w) / 2, y: (1 - h) / 2, w, h });
};

/** Drags one edge or corner of a box. from is where it started, dx and dy are shares of the frame. */
function resizeCrop(from, grab, dx, dy) {
  const least = { w: Math.min(1, 32 / state.source.width), h: Math.min(1, 32 / state.source.height) }, shape = cropShape();
  let left = from.x, top = from.y, right = from.x + from.w, bottom = from.y + from.h;
  if (grab.includes("w")) left = clamp(left + dx, 0, right - least.w);
  if (grab.includes("e")) right = clamp(right + dx, left + least.w, 1);
  if (grab.includes("n")) top = clamp(top + dy, 0, bottom - least.h);
  if (grab.includes("s")) bottom = clamp(bottom + dy, top + least.h, 1);
  if (!shape) return { x: left, y: top, w: right - left, h: bottom - top };

  // A fixed shape grows from the opposite edge or corner, as far as the frame allows.
  const sideways = /[we]/.test(grab), upright = /[ns]/.test(grab);
  const anchorX = grab.includes("w") ? 1 : sideways ? 0 : 0.5, anchorY = grab.includes("n") ? 1 : upright ? 0 : 0.5;
  const pointX = from.x + from.w * anchorX, pointY = from.y + from.h * anchorY;
  const room = (point, anchor) => Math.min(anchor ? point / anchor : 1, anchor < 1 ? (1 - point) / (1 - anchor) : 1);
  let w = !upright ? right - left : !sideways ? (bottom - top) * shape : Math.max(right - left, (bottom - top) * shape);
  w = clamp(w, Math.max(least.w, least.h * shape), Math.min(room(pointX, anchorX), room(pointY, anchorY) * shape));
  const h = w / shape;
  return { x: clamp(pointX - w * anchorX, 0, 1 - w), y: clamp(pointY - h * anchorY, 0, 1 - h), w, h };
}
const moveCrop = (from, dx, dy) => ({ ...from, x: clamp(from.x + dx, 0, 1 - from.w), y: clamp(from.y + dy, 0, 1 - from.h) });

$("cropBox").addEventListener("pointerdown", (event) => {
  if (event.button) return;
  const box = $("cropBox"), area = pictureArea(), from = { ...crop }, grab = event.target.dataset.grab;
  let moved = false;
  box.setPointerCapture(event.pointerId);
  const move = (e) => {
    const x = e.clientX - event.clientX, y = e.clientY - event.clientY;
    if (!moved && Math.hypot(x, y) < 3) return;
    moved = true;
    setCrop(grab ? resizeCrop(from, grab, x / area.width, y / area.height) : moveCrop(from, x / area.width, y / area.height));
  };
  const up = (e) => {
    if (!moved && !grab && e.type === "pointerup") togglePlay();
    for (const kind of ["pointermove", "pointerup", "pointercancel"]) box.removeEventListener(kind, kind === "pointermove" ? move : up);
  };
  box.addEventListener("pointermove", move);
  box.addEventListener("pointerup", up);
  box.addEventListener("pointercancel", up);
});
$("cropBox").addEventListener("keydown", (event) => {
  if (event.key === " ") { event.preventDefault(); return togglePlay(); }
  const step = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[event.key];
  if (!step) return;
  event.preventDefault();
  const [dx, dy] = [step[0] * 0.01, step[1] * 0.01];
  setCrop(event.shiftKey ? resizeCrop(crop, dx ? "e" : "s", dx, dy) : moveCrop(crop, dx, dy));
});

// ---- exact sizes

/** With the shape kept, typing one side works out the other. */
function keepShape(typed) {
  if (!$("keepShape").checked) return;
  const [width, height] = keptSize(), wide = typed === "sizeWidth", other = $(wide ? "sizeHeight" : "sizeWidth");
  if (!$(typed).checkValidity() || $(typed).value === "") return;
  other.value = Math.round((Number($(typed).value) * (wide ? height / width : width / height)) / 2) * 2;
}
for (const id of ["sizeWidth", "sizeHeight"]) $(id).addEventListener("input", () => { keepShape(id); askForPlan(); });
$("keepShape").onchange = () => { keepShape("sizeWidth"); askForPlan(); };
$("ownLimit").addEventListener("input", askForPlan);

function drawSettings() {
  const own = document.querySelector("[name=limit]:checked").value === "own", exact = $("height").value === "own";
  $("ownLimitRow").hidden = !own;
  $("limitNote").hidden = !(settings().limit > 20);
  $("sizeRow").hidden = $("shapeRow").hidden = !exact;
  $("editor").classList.toggle("tall", exact || (own && Boolean(crop)));
}
// Whatever was left half-typed goes back to the number in use.
for (const id of ["ownLimit", "sizeWidth", "sizeHeight"]) $(id).addEventListener("blur", () => { $(id).value = numberIn(id); });

// ---------------------------------------------------------------- finished clips

let shownResults = "";
function drawResults() {
  const key = (state.results || []).map((r) => r.id).join();
  $("results").hidden = !key;
  if (key === shownResults) return;
  shownResults = key;
  $("results").replaceChildren(...state.results.map((result) => {
    const [short, fps] = result.label.split("p");
    const about = `${megabytes(result.size)} MB, ${sizeText({ ...result, short }, result.shaped)}, ${fps} fps, ${clock(result.duration)} long`;
    return resultRow(result, about, () => { watching = result.id; drawPlayer(); });
  }));
}

/** A finished file, with ways to use it. */
function resultRow(result, about, watch) {
  const row = document.createElement("div");
  row.className = "result";
  row.innerHTML = `<div><b></b><small></small></div>
    <button class="main">Copy</button>
    <button class="quiet">Watch it</button>
    <button class="quiet">Show in folder</button>`;
  row.querySelector("b").textContent = result.name;
  row.querySelector("small").textContent = about;
  const [copy, view, reveal] = row.querySelectorAll("button");
  copy.onclick = async () => {
    copy.disabled = true;
    copy.textContent = "Copying…";
    const done = await act("/api/copy", { id: result.id });
    copy.disabled = false;
    copy.textContent = done ? "Copied, now paste it" : "Copy";
    if (done) setTimeout(() => { copy.textContent = "Copy"; }, 6000);
  };
  view.hidden = !watch;
  view.onclick = watch;
  reveal.onclick = () => act("/api/reveal", { id: result.id });
  return row;
}

// ---------------------------------------------------------------- opening

// The start screen stays up until the new video is ready; setUpSource() then leaves it.
function openText(text) {
  lastLink = text;
  return act("/api/open", { text, place: tab });
}
/** The normal Windows file window. Closing it without choosing changes nothing. */
async function chooseFile() {
  if (state.job || $("browse").disabled) return;
  $("browse").disabled = true;
  await act(tab === "gif" ? "/api/gif/browse" : "/api/browse");
  $("browse").disabled = Boolean(state.job);
}
/** Ask before something dropped or pasted takes the place of what's being worked on. */
function mayReplace(name) {
  const now = !$("editor").hidden ? state.source : !$("gif").hidden ? state.still || state.source : null;
  if (!now) return Promise.resolve(true);
  const box = $("replace");
  if (box.open) return Promise.resolve(false);
  $("replaceText").textContent = `“${name}” will replace “${now.title}”. The trim and settings you chose for it are lost. Anything you've already made stays.`;
  box.returnValue = "";
  box.showModal();
  return new Promise((done) => box.addEventListener("close", () => done(box.returnValue === "yes"), { once: true }));
}
$("linkForm").addEventListener("submit", (event) => {
  event.preventDefault();
  openText($("link").value);
});
$("link").addEventListener("input", drawSignIn);
$("browse").onclick = chooseFile;
$("sectionForm").addEventListener("submit", (event) => {
  event.preventDefault();
  const start = readClock($("sectionStart").value), end = readClock($("sectionEnd").value);
  if (start === null || end === null) {
    localError = "Write times like 1:23 or 1:02:03.";
    return drawNotice();
  }
  act("/api/section", { start, end });
});
$("sectionAll").onclick = () => act("/api/section", { all: true });
$("openAnother").onclick = () => {
  goingBack = !goingBack;
  if (!goingBack && state.link) { state.link = null; act("/api/dismiss", { link: true }); }
  video.pause();
  draw();
  if (goingBack) $("link").focus();
};
$("dismiss").onclick = () => act("/api/dismiss");
$("signInWith").onchange = async () => {
  // When a site has just asked for a sign-in, carry on with that link straight after.
  const link = state.error?.kind === "sign-in" ? lastLink : "";
  if (!await act("/api/sign-in", { how: $("signInWith").value, site: signInSite(), link, place: tab })) drawSignIn();
};

$("export").onclick = () => {
  stopWatching();
  video.pause();
  act("/api/export", { ...sel, ...settings() });
};
for (const control of document.querySelectorAll("#editor .settings input, #editor .settings select")) {
  control.addEventListener("change", askForPlan);
}

// ---- dropping or pasting something in

async function takeFiles(files) {
  const file = files[0];
  if (tab === "images" || (tab === "video" && files.every(isPicture))) return addDropped(files);
  if (!await mayReplace(file.name)) return;
  localError = "";
  try {
    const where = tab === "gif" && isPicture(file) ? "/api/pictures/upload?gif=1&name=" : "/api/upload?name=";
    const answer = await fetch(where + encodeURIComponent(file.name), { method: "POST", body: file });
    if (!answer.ok) throw new Error((await answer.json()).error);
  } catch (problem) {
    if (!state.error) { localError = problem.message; drawNotice(); }
  }
}
async function takeText(text) {
  if (!await mayReplace(text.length > 60 ? `${text.slice(0, 60)}…` : text)) return;
  $("link").value = text;
  openText(text);
}
addEventListener("paste", (event) => {
  const text = event.clipboardData.getData("text/plain").trim();
  const typing = event.target.closest?.("textarea, input:not([type=range], [type=checkbox], [type=radio])");
  if ($("replace").open || (typing && text)) return;
  // A copied picture arrives as "image.png", whatever it was called.
  const files = [...event.clipboardData.files].map((file) => file.name === "image.png" ? new File([file], "Pasted image.png", { type: file.type }) : file);
  if (!files.length && !/^https?:\/\/\S+$/i.test(text)) return;
  event.preventDefault();
  if (files.length) takeFiles(files); else takeText(text);
});

let dragDepth = 0;
addEventListener("dragenter", (event) => { event.preventDefault(); dragDepth++; $("drop").hidden = false; });
addEventListener("dragleave", () => { if (--dragDepth <= 0) { dragDepth = 0; $("drop").hidden = true; } });
addEventListener("dragover", (event) => event.preventDefault());
addEventListener("drop", (event) => {
  event.preventDefault();
  dragDepth = 0;
  $("drop").hidden = true;
  const files = [...event.dataTransfer.files];
  const text = event.dataTransfer.getData("text/uri-list") || event.dataTransfer.getData("text/plain");
  if (files.length) takeFiles(files); else if (text) takeText(text.split("\n")[0].trim());
});

let resizing = 0;
addEventListener("resize", () => {
  if (!state.source || $("editor").hidden) return;
  if (plan) drawRuler();
  clearTimeout(resizing);
  resizing = setTimeout(() => drawFilm(state.source), 300);
});
