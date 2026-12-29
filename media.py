"""Everything that touches video: probing, deciding quality, and encoding with ffmpeg."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, replace
from pathlib import Path

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MB = 1_000_000  # Decimal megabytes: the stricter reading of "20 MB".


class MediaError(Exception):
    """A problem worth showing to the user as is."""


class Cancelled(Exception):
    pass


# ---------------------------------------------------------------- tools


def tool_places(name: str) -> list[Path]:
    """Where tools may have come along with Quickslop, or been put by its installers."""
    shared = os.environ.get("QUICKSLOP_TOOLS") or Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Quickslop"
    return [Path(__file__).resolve().parent / name, Path(shared) / name]


def find_tool(name: str) -> str | None:
    """Find ffmpeg/ffprobe: Quickslop's own, on PATH, or next to whichever one is on PATH."""
    for folder in tool_places("tools"):
        if (folder / f"{name}.exe").is_file():
            return str(folder / f"{name}.exe")
    found = shutil.which(name)
    if found:
        return found
    places = [Path("C:/ffmpeg"), Path("C:/ffmpeg/bin")]
    for sibling in ("ffmpeg", "ffprobe"):
        other = shutil.which(sibling)
        if other:
            folder = Path(other).parent
            places += [folder, folder / "bin", folder.parent, folder.parent / "bin"]
    for folder in places:
        exe = folder / f"{name}.exe"
        if exe.is_file():
            return str(exe)
    return None


FFMPEG = find_tool("ffmpeg")
FFPROBE = find_tool("ffprobe")


class Runner:
    """Runs child processes for one job, so that the whole job can be cancelled."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._procs: set[subprocess.Popen] = set()
        self.cancelled = False

    def start(self, args: list[str], **kwargs) -> subprocess.Popen:
        with self._lock:
            if self.cancelled:
                raise Cancelled()
            proc = subprocess.Popen(
                args,
                stdin=subprocess.DEVNULL,
                creationflags=NO_WINDOW,
                text=True,
                encoding="utf-8",
                errors="replace",
                **kwargs,
            )
            self._procs.add(proc)
            return proc

    def done(self, proc: subprocess.Popen) -> None:
        for pipe in (proc.stdout, proc.stderr):
            if pipe:
                pipe.close()
        with self._lock:
            self._procs.discard(proc)
        if self.cancelled:
            raise Cancelled()

    def cancel(self) -> None:
        with self._lock:
            self.cancelled = True
            procs = list(self._procs)
        for proc in procs:
            if proc.args[0] in (FFMPEG, FFPROBE):
                proc.kill()
                continue
            # /T also ends the ffmpeg that yt-dlp starts for itself.
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                creationflags=NO_WINDOW,
            )


# ---------------------------------------------------------------- probing


@dataclass
class Source:
    path: str
    title: str
    duration: float
    width: int  # As displayed, after any rotation.
    height: int
    fps: float
    size: int
    vcodec: str
    pix_fmt: str
    hdr: bool
    audio_tracks: int
    container: str
    busy: float = 1.0  # Bits this footage needs, against typical gameplay. See measure().
    mend: str = ""  # Corrects a colour label that ffmpeg refuses to read. See reading().


def _rate(text: str | None) -> float:
    try:
        top, _, bottom = (text or "").partition("/")
        return float(top) / float(bottom or 1)
    except (ValueError, ZeroDivisionError):
        return 0.0


# Some videos, a few on X among them, say their colours are "reserved", which means nothing, and ffmpeg
# won't touch them. Reading the label as "not stated" is enough.
UNLABEL = "colour_primaries=2:transfer_characteristics=2:matrix_coefficients=2"
MENDS = {"h264": f"h264_metadata={UNLABEL}", "hevc": f"hevc_metadata={UNLABEL}", "av1": f"av1_metadata={UNLABEL.replace('colour', 'color')}"}


def reading(source: Source) -> list[str]:
    """What tells ffmpeg to read this video. Everything that reads one goes through here."""
    return [*(["-bsf:V", source.mend] if source.mend else []), "-i", source.path]


def probe(path: str, title: str | None = None) -> Source:
    if not FFPROBE:
        raise MediaError("ffprobe wasn't found. Install ffmpeg, then start Quickslop again.")
    result = subprocess.run(
        [FFPROBE, "-v", "error", "-show_format", "-show_streams", "-of", "json", path],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=NO_WINDOW,
    )
    try:
        data = json.loads(result.stdout or "{}")
    except json.JSONDecodeError:
        data = {}
    streams = data.get("streams", [])
    video = next(
        (
            s
            for s in streams
            if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")
        ),
        None,
    )
    if not video:
        raise MediaError("There's no video in that file. Choose an MP4, MKV, MOV or WebM.")
    fmt = data.get("format", {})
    duration = float(fmt.get("duration") or video.get("duration") or 0)
    if duration <= 0.05:
        raise MediaError("That video has no length. It may still be recording, or be damaged.")

    width, height = int(video["width"]), int(video["height"])
    sar = _rate((video.get("sample_aspect_ratio") or "1:1").replace(":", "/")) or 1.0
    width = round(width * sar)
    for side in video.get("side_data_list", []):
        if abs(int(float(side.get("rotation", 0)))) % 180 == 90:
            width, height = height, width

    fps = _rate(video.get("avg_frame_rate")) or _rate(video.get("r_frame_rate")) or 30.0
    return Source(
        path=path,
        title=title or Path(path).stem,
        duration=duration,
        width=width,
        height=height,
        fps=fps,
        size=int(fmt.get("size") or os.path.getsize(path)),
        vcodec=video.get("codec_name", ""),
        pix_fmt=video.get("pix_fmt", ""),
        hdr=video.get("color_transfer") in ("smpte2084", "arib-std-b67"),
        audio_tracks=sum(s.get("codec_type") == "audio" for s in streams),
        container=fmt.get("format_name", ""),
        mend=MENDS.get(video.get("codec_name"), "") if video.get("color_space") == "reserved" else "",
    )


# ---------------------------------------------------------------- planning
#
# A file of fixed size gives every second of video a fixed number of bits, so
# length decides quality. good_kbps() is the bitrate at which typical gameplay
# looks clean in H.264, and each step below says what share of that it needs.
# The shares come from VMAF scores of real captures: they sit where the larger
# picture stops looking better than the next one down.

HEADROOM = 0.975  # Leaves room for the MP4 container and encoder drift.
CAP = 2.0  # Past this, more bits only make the upload slower.
LEAST_KBPS = 60  # Below this there is no picture worth the name.

TIERS = ["sharp", "good", "fair", "rough", "bad"]
HEIGHTS = [2160, 1440, 1080, 720, 480, 360]
LARGEST = 4096  # Pixels along one side. Many players stop there for H.264.
STEPS = [  # short side, full frame rate, share of good_kbps needed, how it looks
    (1440, True, 0.60, "sharp"),
    (1080, True, 0.60, "sharp"),
    (720, True, 0.50, "good"),
    (720, False, 0.45, "good"),
    (480, False, 0.50, "fair"),
    (480, False, 0.33, "rough"),
    (360, False, 0.42, "rough"),
]


def good_kbps(width: int, height: int, fps: float, busy: float = 1.0) -> float:
    pixels = width * height / (1920 * 1080)
    return 5000 * pixels**0.75 * (fps / 60) ** 0.62 * busy


def measure(source: Source) -> float:
    """How busy the footage is, from encoding eight short samples of it. Takes a few seconds."""
    fps, _ = full_and_half_fps(source.fps)
    width, height = frame_size(source, 720)
    count = 8 if source.duration > 8 else 1
    seconds = min(2.0, source.duration / count)

    def sample(index: int) -> float:
        at = (index + 0.5) * source.duration / count - seconds / 2
        result = subprocess.run(
            [FFMPEG, "-v", "error", "-ss", f"{at:.2f}", "-t", f"{seconds:.2f}", *reading(source)]
            + ["-map", "0:v:0", "-vf", f"fps={fps},scale={width}:{height},format=yuv420p"]
            + ["-c:v", "libx264", "-preset", "veryfast", "-crf", "28", "-g", "9999", "-threads", "4"]
            + ["-f", "framecrc", "pipe:1"],
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            creationflags=NO_WINDOW,
            timeout=40,
        )
        rows = [line.split(",") for line in result.stdout.splitlines() if line[:1].isdigit()]
        kbits = [int(row[4]) * 8 / 1000 for row in rows]
        # The first frame is a whole picture, which a real clip has only every few seconds.
        return kbits[0] / 6 + sum(kbits[1:]) / seconds

    try:
        with ThreadPoolExecutor(3) as pool:
            found = sum(pool.map(sample, range(count))) / count
    except (OSError, IndexError, ValueError, subprocess.SubprocessError):
        return 1.0
    # Calm footage saves less than its raw bitrate suggests, hence the square root.
    return round(min(1.6, max(0.4, (found / good_kbps(width, height, fps)) ** 0.5)), 3)


def audio_kbps(total_kbps: float, sound: str, tracks: int) -> int:
    """A twelfth of the budget goes to sound, within reason."""
    if sound == "mute" or not tracks:
        return 0
    return int(min(128, max(48, total_kbps / 12)))


def full_and_half_fps(fps: float) -> tuple[float, float]:
    full = fps
    while full > 61:
        full /= 2
    if fps > 61 and full < 45:  # 75, 90 and 100 fps don't halve to anything smooth.
        full = 60.0
    return round(full, 3), round(full / 2 if full > 40 else full, 3)


def frame_size(source: Source, short_side: int) -> tuple[int, int]:
    """Scale so the short side matches, never upscaling. Sides must be even."""
    ratio = min(1.0, short_side / min(source.width, source.height))
    return tuple(max(2, round(side * ratio / 2) * 2) for side in (source.width, source.height))


@dataclass
class Settings:
    limit_mb: float = 20
    height: int = 0  # 0 means automatic.
    fps: str = "auto"  # auto, full or half
    sound: str = "keep"  # keep, mix or mute
    size: tuple[int, int] | None = None  # An exact width and height, instead of a resolution.
    crop: tuple[float, float, float, float] | None = None  # Left, top, width and height, as shares of the frame.


def cropped(source: Source, settings: Settings) -> Source:
    """The source as if it had been recorded with only the part that's kept."""
    if not settings.crop:
        return source
    _, _, wide, high = settings.crop
    return replace(source, width=max(2, round(source.width * wide)), height=max(2, round(source.height * high)))


def steps_for(source: Source, settings: Settings) -> list[dict]:
    """The ways these settings allow a clip to be made, best first."""
    short = min(source.width, source.height)
    full, half = full_and_half_fps(source.fps)
    if settings.height or settings.size:
        side = min(settings.size or (settings.height, short))
        best = next(tier for least, tier in ((900, "sharp"), (720, "good"), (480, "fair"), (0, "rough")) if side >= least)
        if side >= short:
            best = "sharp"
        worst = lambda tier: max(best, tier, key=TIERS.index)  # noqa: E731
        wanted = [(side, True, 0.60, best), (side, True, 0.50, worst("good"))]
        wanted += [(side, False, 0.50, worst("good")), (side, False, 0.35, "rough"), (side, False, 0, "bad")]
    else:
        wanted = [step for step in STEPS if step[0] <= short]
        if short <= 1440 and (not wanted or wanted[0][3] != "sharp" or wanted[0][0] < short):
            wanted.insert(0, (short, True, 0.60, "sharp"))  # The original size always gets a step.
        if short < 360:
            wanted.append((short, False, 0.42, "rough"))
    out = []
    for side, is_full, share, tier in wanted:
        if settings.fps != "auto":
            is_full = settings.fps == "full"
        width, height = settings.size or frame_size(source, side)
        step = dict(width=width, height=height, short=min(width, height), fps=full if is_full else half, tier=tier)
        step["need"] = share * good_kbps(width, height, step["fps"], source.busy)
        if not out or step["need"] < out[-1]["need"]:
            out.append(step)
    return out


def _longest(settings: Settings, tracks: int, need_kbps: float) -> float:
    """Longest clip, in seconds, that still leaves need_kbps for the picture."""
    total = need_kbps
    if tracks and settings.sound != "mute":  # audio_kbps() turned around.
        total = min(max(need_kbps * 12 / 11, need_kbps + 48), need_kbps + 128)
    return settings.limit_mb * MB * 8 / 1000 * HEADROOM / total


def plan(source: Source, start: float, end: float, settings: Settings) -> dict:
    """Decide how start..end will be encoded, and how good that will look."""
    start = max(0.0, min(start, source.duration))
    end = max(start, min(end, source.duration))
    length = max(0.1, end - start)
    total = settings.limit_mb * MB * 8 / 1000 * HEADROOM / length
    audio = audio_kbps(total, settings.sound, source.audio_tracks)
    room = total - audio

    steps = steps_for(cropped(source, settings), settings)
    choice = next((step for step in steps if room >= step["need"]), None)
    # Automatic mode won't hand over something nobody can follow. Picking the
    # resolution by hand overrides that, with a warning.
    fits = choice is not None and room >= LEAST_KBPS
    choice = choice or steps[-1]
    plain = good_kbps(choice["width"], choice["height"], choice["fps"])

    # How long the clip may get before each drop in quality, for the timeline.
    ladder = [
        {"tier": s["tier"], "label": rung_label(s), "until": _longest(settings, source.audio_tracks, s["need"])}
        for s in steps
        if s["need"]
    ]
    longest = ladder[-1]["until"]
    if settings.height or settings.size:
        longest = _longest(settings, source.audio_tracks, LEAST_KBPS)

    video = min(room, plain * CAP)
    return {
        **{key: choice[key] for key in ("width", "height", "short", "fps")},
        "label": rung_label(choice),
        "video_kbps": round(video),
        "audio_kbps": audio,
        "tier": choice["tier"] if fits else "bad",
        "fits": fits,
        "length": length,
        "start": start,
        "end": end,
        "longest": longest,
        "ladder": ladder,
        "estimate": round((video + audio) * length * 1000 / 8),
        "copy": can_copy(source, start, end, settings),
        "crop": settings.crop,
    }


def rung_label(rung: dict) -> str:
    return f"{rung['short']}p{round(rung['fps'])}"


def can_copy(source: Source, start: float, end: float, settings: Settings) -> bool:
    """True when the original already does the job and re-encoding would only hurt it."""
    return (
        start <= 0.05
        and end >= source.duration - 0.05
        and source.size <= settings.limit_mb * MB * 0.995
        and source.vcodec == "h264"
        and source.pix_fmt in ("yuv420p", "yuvj420p")
        and "mp4" in source.container
        and not (settings.height or settings.size or settings.crop)
        and settings.fps == "auto"
        and settings.sound == "keep"
    )


# ---------------------------------------------------------------- encoding


def _run_ffmpeg(runner: Runner, args: list[str], seconds: float, on_progress) -> None:
    with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as errors:
        proc = runner.start(
            [FFMPEG, "-hide_banner", "-v", "error", "-nostats", "-progress", "pipe:1", "-y", *args],
            stdout=subprocess.PIPE,
            stderr=errors,
        )
        for line in proc.stdout:
            key, _, value = line.strip().partition("=")
            if key == "out_time_us" and value.lstrip("-").isdigit():
                on_progress(min(1.0, max(0.0, int(value) / 1e6 / seconds)))
        code = proc.wait()
        runner.done(proc)
        if code:
            errors.seek(0)
            detail = (errors.read().strip().splitlines() or ["no details"])[-1]
            raise MediaError(f"ffmpeg couldn't process this video: {detail[:300]}")


def _picture_filters(source: Source, chosen: dict) -> str:
    size = f"{chosen['width']}:{chosen['height']}"
    steps = [f"fps={chosen['fps']}"]
    if chosen.get("crop"):
        left, top, wide, high = chosen["crop"]
        steps.append(f"crop=iw*{wide:.5f}:ih*{high:.5f}:iw*{left:.5f}:ih*{top:.5f}")
    if source.hdr:
        # Without this, HDR recordings come out grey and washed out.
        steps += [
            f"scale={size}:flags=lanczos",
            "zscale=t=linear:npl=100",
            "format=gbrpf32le",
            "zscale=p=bt709",
            "tonemap=hable:desat=0",
            "zscale=t=bt709:m=bt709:r=tv",
        ]
    else:
        steps.append(f"scale={size}:flags=lanczos")
    return ",".join([*steps, "setsar=1", "format=yuv420p"])


def _audio_args(source: Source, chosen: dict, sound: str) -> list[str]:
    if not chosen["audio_kbps"]:
        return ["-an"]
    if sound == "mix" and source.audio_tracks > 1:
        inputs = "".join(f"[0:a:{i}]" for i in range(source.audio_tracks))
        mix = f"{inputs}amix=inputs={source.audio_tracks}:duration=longest:normalize=0,alimiter=limit=0.95[a]"
        args = ["-filter_complex", mix, "-map", "[a]"]
    else:
        args = ["-map", "0:a:0"]
    channels = "1" if chosen["audio_kbps"] < 64 else "2"
    return [*args, "-c:a", "aac", "-b:a", f"{chosen['audio_kbps']}k", "-ac", channels, "-ar", "48000"]


def export(source: Source, chosen: dict, settings: Settings, target: Path, runner: Runner, on_progress) -> None:
    """Write target, always smaller than the limit. on_progress(fraction, label)."""
    limit = int(settings.limit_mb * MB)
    if chosen["copy"]:
        on_progress(0.5, "Already small enough, copying")
        shutil.copyfile(source.path, target)
        return
    if not FFMPEG:
        raise MediaError("ffmpeg wasn't found. Install ffmpeg, then start Quickslop again.")

    length = chosen["length"]
    common = ["-ss", f"{chosen['start']:.3f}", "-t", f"{length:.3f}", *reading(source)]
    picture = ["-map", "0:v:0", "-vf", _picture_filters(source, chosen), "-c:v", "libx264"]
    picture += ["-preset", "slow", "-profile:v", "high"]
    if source.hdr:
        picture += ["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709"]
    kbps = chosen["video_kbps"]
    partial = target.with_name(target.stem + ".part.mp4")

    with tempfile.TemporaryDirectory(prefix="quickslop-") as temp:
        log = str(Path(temp) / "pass")
        try:
            for attempt in range(4):
                rate = ["-b:v", f"{kbps}k", "-maxrate", f"{kbps * 3}k", "-bufsize", f"{kbps * 6}k"]
                passes = ["-passlogfile", log]
                if attempt == 0:
                    _run_ffmpeg(
                        runner,
                        [*common, *picture, *rate, "-pass", "1", *passes, "-an", "-f", "null", "NUL"],
                        length,
                        lambda f: on_progress(f * 0.35, "Studying the footage"),
                    )
                label = "Compressing" if attempt == 0 else "A little over, tightening"
                _run_ffmpeg(
                    runner,
                    [*common, *picture, *rate, "-pass", "2", *passes]
                    + _audio_args(source, chosen, settings.sound)
                    + ["-map_metadata", "-1", "-movflags", "+faststart", str(partial)],
                    length,
                    lambda f: on_progress(0.35 + f * 0.65, label),
                )
                size = partial.stat().st_size
                if size < limit:
                    os.replace(partial, target)
                    return
                kbps = max(40, int(kbps * limit / size * 0.96))
            raise MediaError("Couldn't get this under the limit. Trim it a little shorter and try again.")
        finally:
            partial.unlink(missing_ok=True)


def make_preview(source: Source, target: Path, runner: Runner, on_progress) -> None:
    """A light H.264 copy, only for watching in the app when the original won't play there."""
    width, height = frame_size(source, 540)
    chosen = {"width": width, "height": height, "fps": min(30.0, source.fps)}
    args = [*reading(source), "-map", "0:v:0", "-map", "0:a:0?", "-vf", _picture_filters(source, chosen)]
    args += ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "26", "-g", "30"]
    args += ["-c:a", "aac", "-b:a", "128k", "-ac", "2", "-movflags", "+faststart", str(target)]
    _run_ffmpeg(runner, args, source.duration, on_progress)


def thumbnail(source: Source, at: float) -> bytes:
    result = subprocess.run(
        [FFMPEG, "-v", "error", "-ss", f"{at:.3f}", *reading(source), "-map", "0:v:0"]
        + ["-frames:v", "1", "-vf", "scale=-2:120", "-q:v", "5", "-f", "mjpeg", "pipe:1"],
        capture_output=True,
        stdin=subprocess.DEVNULL,
        creationflags=NO_WINDOW,
        timeout=20,
    )
    return result.stdout


def describe(source: Source) -> dict:
    return asdict(source)
