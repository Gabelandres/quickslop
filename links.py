"""YouTube links, by way of yt-dlp running as a separate process."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import browsers
import media
from media import MediaError, Runner

LIB = Path(__file__).resolve().parent / "lib"
SIGN_IN = "sign-in"  # Lets the app offer the sign-in choices next to the message.


class LinkError(MediaError):
    def __init__(self, message: str, kind: str = "") -> None:
        super().__init__(message)
        self.kind = kind


def is_link(text: str) -> bool:
    return bool(re.match(r"https?://\S+$", text.strip(), re.I))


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
def _command(cookies: dict | None):
    """The start of a yt-dlp command. Cookies from a sign-in window only exist while it's in use."""
    command = [sys.executable.replace("pythonw.exe", "python.exe"), "-m", "yt_dlp"]
    command += ["--ignore-config", "--no-playlist", "--no-warnings", "--js-runtimes", "node"]
    if cookies and cookies.get("file"):
        command += ["--cookies", cookies["file"]]
    elif cookies and cookies.get("browser"):
        command += ["--cookies-from-browser", cookies["browser"]]
    if not (cookies and cookies.get("window")):
        yield command
        return
    with tempfile.TemporaryDirectory(prefix="quickslop-") as folder:
        jar = Path(folder) / "cookies.txt"
        try:
            browsers.save_cookies(cookies["window"], jar)
        except MediaError as problem:
            raise LinkError(str(problem), SIGN_IN) from None
        yield [*command, "--cookies", str(jar)]


def _environment() -> dict:
    env = dict(os.environ, PYTHONPATH=str(LIB), PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    tools = {str(Path(tool).parent) for tool in (media.FFMPEG, media.FFPROBE) if tool}
    tools |= {str(folder) for folder in media.tool_places("tools") if folder.is_dir()}  # Node.js may be there.
    env["PATH"] = os.pathsep.join([*tools, env.get("PATH", "")])
    return env


def _explain(output: str, cookies: dict | None = None) -> LinkError:
    errors = [line for line in output.splitlines() if line.startswith("ERROR")]
    text = errors[-1] if errors else output.strip()[-300:]
    low = text.lower()
    if "not a bot" in low or "confirm your age" in low or "sign in" in low or "login required" in low:
        if cookies and cookies.get("browser"):
            return LinkError("YouTube didn't accept that. Sign in to YouTube in Firefox, then try again, or choose another browser.", SIGN_IN)
        if cookies:
            return LinkError("YouTube didn't accept that sign-in. Delete it under Saved sign-ins, then choose a browser again.", SIGN_IN)
        return LinkError("YouTube wants you to be signed in for this video. Choose a browser under the link.", SIGN_IN)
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


def look_up(url: str, folder: Path, cookies: dict | None, runner: Runner) -> dict:
    """Read a link's title and length, without downloading the video."""
    with _command(cookies) as command:
        proc = runner.start(
            [*command, "--dump-single-json", "--", url],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=_environment(),
        )
        out, err = proc.communicate()
        runner.done(proc)
    if proc.returncode:
        raise _explain(err, cookies)
    try:
        info = json.loads(out)
    except json.JSONDecodeError:
        raise _explain(err) from None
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
        "-f", "bv*[height<=1080]+ba/b[height<=1080]/bv*+ba/b",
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
    with _command(cookies) as command:
        saved, log = _follow([*command, *options], section, runner, on_progress)
    if not saved or not Path(saved).is_file():
        raise _explain("\n".join(log[-40:]), cookies)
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
