"""Links to videos, GIFs and pictures. yt-dlp does the finding, running as a separate process."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import uuid
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import browsers
import media
from media import MB, Cancelled, MediaError, Runner
from posts import AGENT, PICTURE

LIB = Path(__file__).resolve().parent / "lib"
SIGN_IN = "sign-in"  # Lets the app offer the sign-in choices next to the message.
HOSTS = {  # The odd ones are what people use to make posts show up properly in Discord.
    "youtube": ("youtube.com", "youtu.be", "youtube-nocookie.com"),
    "x": ("x.com", "twitter.com", "fxtwitter.com", "vxtwitter.com", "fixupx.com", "fixvx.com"),
    "reddit": ("reddit.com", "redd.it", "redditmedia.com", "rxddit.com", "vxreddit.com"),
}
ENDINGS = {"image/jpeg": ".jpg", "image/svg+xml": ".svg", "image/x-icon": ".ico", "image/vnd.microsoft.icon": ".ico"}
MOST = 300 * MB  # For one picture.


class LinkError(MediaError):
    def __init__(self, message: str, kind: str = "") -> None:
        super().__init__(message)
        self.kind = kind


def is_link(text: str) -> bool:
    return bool(re.match(r"https?://\S+$", text.strip(), re.I))


def site_of(url: str) -> str:
    """youtube, x, reddit, or nothing for anywhere else."""
    host = urlparse(url.strip()).hostname or ""
    return next((site for site, places in HOSTS.items() if browsers.belongs(host, places)), "")


def is_picture(url: str) -> bool:
    """Whether a link goes straight to a picture file, going by its looks."""
    parts = urlparse(url.strip())
    host = (parts.hostname or "").lower()
    return bool(PICTURE.search(parts.path)) or host in ("i.redd.it", "preview.redd.it", "pbs.twimg.com")


def start_time(url: str) -> float:
    """Reads the ?t=1h2m3s or ?t=90 that "copy link at current time" adds."""
    query = parse_qs(urlparse(url).query)
    text = (query.get("t") or query.get("start") or [""])[0]
    if re.fullmatch(r"\d+", text):
        return float(text)
    match = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?", text)
    hours, minutes, seconds = (int(part or 0) for part in match.groups()) if match else (0, 0, 0)
    return float(hours * 3600 + minutes * 60 + seconds)


@contextmanager
def _sign_in(cookies: dict | None, site: str):
    """Which sign-in to use, as posts.py takes it. Cookies from a sign-in window only exist while in use."""
    if not (cookies and cookies.get("window")):
        yield dict(cookies or {})
        return
    with tempfile.TemporaryDirectory(prefix="quickslop-") as folder:
        jar = Path(folder) / "cookies.txt"
        try:
            browsers.save_cookies(cookies["window"], site, jar)
        except MediaError as problem:
            raise LinkError(str(problem), SIGN_IN) from None
        yield {"file": str(jar)}


@contextmanager
def _command(cookies: dict | None, site: str):
    """The start of a yt-dlp command."""
    command = [sys.executable.replace("pythonw.exe", "python.exe"), "-m", "yt_dlp"]
    command += ["--ignore-config", "--no-playlist", "--no-warnings", "--js-runtimes", "node"]
    with _sign_in(cookies, site) as chosen:
        if chosen.get("file"):
            command += ["--cookies", chosen["file"]]
        elif chosen.get("browser"):
            command += ["--cookies-from-browser", chosen["browser"]]
        yield command


def _environment() -> dict:
    env = dict(os.environ, PYTHONPATH=str(LIB), PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    tools = {str(Path(tool).parent) for tool in (media.FFMPEG, media.FFPROBE) if tool}
    tools |= {str(folder) for folder in media.tool_places("tools") if folder.is_dir()}  # Node.js may be there.
    env["PATH"] = os.pathsep.join([*tools, env.get("PATH", "")])
    return env


def _refused(site: str, cookies: dict | None) -> LinkError:
    """The site wants an account, or a different one."""
    if not site:
        return LinkError("That site wants you to be signed in, and Quickslop can only do that for YouTube, X and Reddit.")
    name, thing = browsers.SITES[site][0], "video" if site == "youtube" else "post"
    if not cookies:
        return LinkError(f"{name} wants you to be signed in for this {thing}. Choose a browser under the link.", SIGN_IN)
    if cookies.get("browser"):
        return LinkError(f"{name} didn't accept that. Sign in to {name} in Firefox, then try again, or choose another browser.", SIGN_IN)
    if cookies.get("window"):
        return LinkError(f"{name} didn't accept that sign-in. Delete it under Saved sign-ins, then choose a browser again.", SIGN_IN)
    return LinkError(f"{name} didn't accept that cookies.txt file. Export it again while you're signed in to {name}.", SIGN_IN)


WANTS_ACCOUNT = ("not a bot", "confirm your age", "sign in", "login required", "authentication", "not authorized", "logged in", "log in")


def _explain(output: str, cookies: dict | None = None, site: str = "") -> LinkError:
    errors = [line for line in output.splitlines() if line.startswith("ERROR")]
    text = errors[-1] if errors else output.strip()[-300:]
    low = text.lower()
    if any(words in low for words in WANTS_ACCOUNT):
        return _refused(site, cookies)
    if "could not copy" in low or "decrypt" in low or "cookies database" in low or "cookies file" in low:
        return LinkError("Couldn't read that sign-in. Choose another browser, or export the file again.", SIGN_IN)
    if "private video" in low:
        return LinkError("That video is private.")
    if "unavailable" in low or "not available" in low or "removed" in low:
        return LinkError("That video isn't available. It may be deleted, or blocked in your country.")
    if "unsupported url" in low:
        return LinkError("That link doesn't lead to a video Quickslop can read.")
    if "getaddrinfo" in low or "timed out" in low or "failed to resolve" in low:
        return LinkError("Couldn't reach the site. Check your connection and try again.")
    if "no module named" in low:
        return LinkError('The downloader is missing. Close Quickslop and open it with "Start Quickslop.bat".')
    clean = re.sub(r"^ERROR:\s*(\[[^\]]+\]\s*)?", "", text).strip()
    return LinkError(f"The download failed: {clean[:240] or 'no reason given'}")


def read_post(url: str, site: str, cookies: dict | None, runner: Runner) -> dict:
    """What's in an X or Reddit post: its title, and its videos, GIFs and pictures in order."""
    with _sign_in(cookies, site) as chosen:
        request = json.dumps({"site": site, "url": url, **chosen})
        python = sys.executable.replace("pythonw.exe", "python.exe")
        proc = runner.start(
            [python, "-B", str(Path(__file__).with_name("posts.py")), request],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=_environment(),
        )
        out, err = proc.communicate()
        runner.done(proc)
    try:
        post = json.loads(out)
    except json.JSONDecodeError:
        raise _explain(err, cookies, site) from None
    name = browsers.SITES[site][0]
    why = post.get("why")
    if why == "sign-in" or (why == "gone" and not cookies):
        problem = _refused(site, cookies)
        if why == "gone":
            problem = LinkError(f"{name} won't show that post to someone who's signed out. It may be deleted or age-restricted.", SIGN_IN)
        raise problem
    if why == "gone":
        raise LinkError("That post isn't available. It may be deleted or private.")
    if why == "empty":
        raise LinkError("There's no video, GIF or picture in that post.")
    if "error" in post:
        raise _explain(post["error"], cookies, site)
    return post


def fetch_picture(url: str, folder: Path, runner: Runner) -> Path:
    """Save a picture from the web."""
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / uuid.uuid4().hex[:12]
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": AGENT}), timeout=20) as answer:
            kind = answer.headers.get_content_type()
            if not kind.startswith("image/") and not (kind == "application/octet-stream" and is_picture(url)):
                raise LinkError("That link doesn't lead to a picture. For a video, use the Video or GIF tab.")
            ending = PICTURE.search(urlparse(url).path)
            target = target.with_suffix(ending.group(0).lower() if ending else ENDINGS.get(kind, f".{kind[6:]}"))
            size = 0
            with target.open("wb") as file:
                while chunk := answer.read(1 << 18):
                    if runner.cancelled:
                        raise Cancelled()
                    size += len(chunk)
                    if size > MOST:
                        raise LinkError(f"That picture is over {MOST // MB} MB.")
                    file.write(chunk)
        return target
    except urllib.error.HTTPError as problem:
        gone = problem.code in (404, 410)
        raise LinkError("That picture isn't there any more." if gone else f"That site wouldn't hand over the picture ({problem.code}).") from None
    except (OSError, ValueError):
        target.unlink(missing_ok=True)
        raise LinkError("Couldn't get that picture. Check your connection and try again.") from None
    except (Cancelled, LinkError):
        target.unlink(missing_ok=True)
        raise


def glimpse(url: str) -> tuple[str, bytes] | None:
    """A small picture of something in a post, to choose by."""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": AGENT}), timeout=10) as answer:
            kind = answer.headers.get_content_type()
            return (kind, answer.read(5 * MB)) if kind in ("image/jpeg", "image/png", "image/webp", "image/gif") else None
    except (OSError, ValueError):
        return None


def look_up(url: str, folder: Path, cookies: dict | None, runner: Runner) -> dict:
    """Read a link's title and length, without downloading the video."""
    site = site_of(url)
    with _command(cookies, site) as command:
        proc = runner.start(
            [*command, "--dump-single-json", "--", url],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=_environment(),
        )
        out, err = proc.communicate()
        runner.done(proc)
    if proc.returncode:
        raise _explain(err, cookies, site)
    try:
        info = json.loads(out)
    except json.JSONDecodeError:
        raise _explain(err, cookies, site) from None
    if info.get("_type") == "playlist":
        raise LinkError("That's a playlist. Open one video in it and paste that link.")
    if info.get("is_live") or info.get("live_status") == "is_upcoming":
        raise LinkError("That stream is still live. Try again once the replay is up.")
    saved = folder / "link.info.json"
    saved.write_text(out, encoding="utf-8")
    return {
        "url": url,
        "title": info.get("title") or "video",
        "duration": float(info.get("duration") or 0),
        "start": start_time(url),
        "info_file": str(saved),
    }


def download(link: dict, section: tuple[float, float] | None, folder: Path, name: str,
             cookies: dict | None, runner: Runner, on_progress) -> str:
    """Download a looked-up link, or only section (start, end) of it. Returns the file path."""
    options = [
        # H.264 first: it previews without converting, and is never HDR.
        # The last two are for videos without any sound, as GIFs on X are.
        "-f", "bv*[height<=1080]+ba/b[height<=1080]/bv*+ba/b/bv*[height<=1080]/bv*",
        "-S", "res:1080,fps,vcodec:h264,acodec:aac",
        "--merge-output-format", "mp4/mkv",
        "--no-quiet", "--newline", "--progress",  # --print would hide partial downloads' progress
        "--progress-template", "download:QUICKSLOP %(progress.downloaded_bytes)s "
        "%(progress.total_bytes)s %(progress.total_bytes_estimate)s",
        "--print", "after_move:SAVED %(filepath)s", "--no-simulate",
        "-o", str(folder / f"{name}.%(ext)s"),
    ]  # fmt: skip
    if section:
        options += ["--download-sections", f"*{section[0]:.2f}-{section[1]:.2f}"]
    options += ["--load-info-json", link["info_file"]]
    site = site_of(link["url"])
    with _command(cookies, site) as command:
        saved, log = _follow([*command, *options], section, runner, on_progress)
    if not saved or not Path(saved).is_file():
        raise _explain("\n".join(log[-40:]), cookies, site)
    return saved


def _follow(command: list[str], section: tuple[float, float] | None, runner: Runner, on_progress) -> tuple[str, list[str]]:
    """Run a download. Returns where the file went, or "" if it failed, and what yt-dlp said."""
    proc = runner.start(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=_environment())
    saved, log, part, last = "", [], 0, 0.0
    for line in proc.stdout:
        line = line.strip()
        if line.startswith("QUICKSLOP ") and section:
            continue  # Partial downloads report through ffmpeg, below.
        if line.startswith("QUICKSLOP "):
            done, total, guess = (None if v in ("NA", "None") else float(v) for v in line.split()[1:4])
            total = total or guess
            if done is None or not total:
                continue
            now = min(1.0, done / total)
            if now < last - 0.5:
                part += 1  # The picture and the sound arrive as two files.
            last = now
            on_progress(now * 0.92 if part == 0 else 0.92 + now * 0.07)
        elif section and (match := re.search(r"time=(\d+):(\d+):([\d.]+)", line)):
            hours, minutes, seconds = match.groups()
            at = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
            on_progress(min(0.99, at / max(1.0, section[1] - section[0])))
        elif line.startswith("SAVED "):
            saved = line[6:]
        else:
            log.append(line)
    code = proc.wait()
    runner.done(proc)
    return "" if code else saved, log
