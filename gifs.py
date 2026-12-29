"""GIFs from parts of a video or from a picture: loops, speeds, a caption bar and meme openings."""
from __future__ import annotations

import base64
import binascii
import io
import math
import os
import random
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

import images
import media
from images import Image, ImageDraw, ImageFilter, numpy
from media import MB, MediaError, Runner

LONGEST = 60  # Seconds. Past this a GIF is enormous, and a video does the job better.
MOST_BYTES = 2_500_000_000  # Unpacked frames, kept on disk while working.
WAYS = ("forward", "back", "bounce")
SIZES = (320, 480, 640, 800)
RATES = (10, 15, 20, 25, 33)


@dataclass(frozen=True)
class Part:
    start: float
    end: float
    speed: float = 1.0
    times: int = 1
    way: str = "forward"

    @property
    def seconds(self) -> float:
        return (self.end - self.start) / self.speed * self.times * (2 if self.way == "bounce" else 1)


@dataclass(frozen=True)
class Recipe:
    parts: tuple[Part, ...] = ()  # For a video.
    length: float = 3.0  # For a picture.
    size: int = 480  # Longest side of the picture, without the caption bar.
    fps: int = 20
    limit_mb: float = 20
    opening: str = "none"
    forever: bool = True
    bar: Image.Image | None = None  # The caption, already drawn on white.
    bar_at: str = "top"


def read_recipe(data: dict, duration: float | None) -> Recipe:
    """Check what the window sent. duration is the video's, or None for a picture."""
    parts = []
    if duration is not None:
        for raw in list(data.get("parts") or [])[:20]:
            start, end = max(0.0, float(raw["start"])), min(duration, float(raw["end"]))
            part = Part(start, end, float(raw.get("speed", 1)), int(raw.get("times", 1)), str(raw.get("way", "forward")))
            if not (0.1 <= part.speed <= 8 and 1 <= part.times <= 20 and part.way in WAYS):
                raise ValueError("speed, repeats or direction")
            if end - start < 0.04:
                raise MediaError("Each part needs an end that comes after its start.")
            parts.append(part)
        if not parts:
            raise MediaError("Pick the part of the video to use.")
    recipe = Recipe(
        parts=tuple(parts),
        length=float(data.get("length", 3)),
        size=int(data.get("size", 480)),
        fps=int(data.get("fps", 20)),
        limit_mb=float(data.get("limit") or 0),
        opening=str(data.get("opening", "none")),
        forever=bool(data.get("forever", True)),
        bar=_read_bar(data.get("bar")),
        bar_at=str(data.get("barAt", "top")),
    )
    if recipe.size not in SIZES or recipe.fps not in RATES or recipe.limit_mb not in (0, 10, 20):
        raise ValueError("size, smoothness or limit")
    if recipe.opening not in OPENINGS or recipe.bar_at not in ("top", "bottom"):
        raise ValueError("opening or caption")
    seconds = sum(part.seconds for part in parts) if duration is not None else recipe.length
    if not 0.1 <= seconds <= LONGEST:
        raise MediaError(f"GIFs can be up to {LONGEST} seconds long, and this is {seconds:.0f}. Shorten it or speed it up.")
    return recipe


def _read_bar(text: str | None) -> Image.Image | None:
    if not text:
        return None
    try:
        bar = Image.open(io.BytesIO(base64.b64decode(text.split(",", 1)[1], validate=True)), formats=["PNG"])
        if bar.width > 2000 or bar.height > 2000:
            raise ValueError
        return images._flatten(bar.convert("RGBA"))
    except (IndexError, ValueError, OSError, binascii.Error):
        raise MediaError("The caption couldn't be read. Change it a little and try again.") from None


# ---------------------------------------------------------------- openings
#
# Each takes how far along it is (0 to 1) and the picture, and returns the
# picture as it looks at that moment. At 1 it is simply the picture.


def _out(t: float, power: float = 3) -> float:
    return 1 - (1 - t) ** power


def _placed(image, scale: float, angle: float = 0, dx: float = 0, dy: float = 0, paper=(0, 0, 0)):
    """The picture scaled, turned and moved about its centre, on a plain background."""
    w, h = image.size
    scale = max(scale, 0.004)
    turn = math.radians(angle)
    a, b = math.cos(turn) / scale, math.sin(turn) / scale
    cx, cy = w / 2 + dx, h / 2 + dy
    matrix = (a, b, w / 2 - a * cx - b * cy, -b, a, h / 2 + b * cx - a * cy)
    return image.transform((w, h), Image.Transform.AFFINE, matrix, Image.Resampling.BICUBIC, fillcolor=paper)


def _through(image, draw_hole, soft: float = 0):
    """Black, except for what shows through a hole."""
    mask = Image.new("L", image.size, 0)
    draw_hole(ImageDraw.Draw(mask))
    if soft:
        mask = mask.filter(ImageFilter.GaussianBlur(soft))
    return Image.composite(image, Image.new("RGB", image.size), mask)


def _boom(t, image):
    left, shake = (1 - t) ** 2.2, random.Random(int(t * 997))
    reach = image.width * 0.05 * left
    out = _placed(image, 1 + 1.5 * left, shake.uniform(-7, 7) * left, shake.uniform(-reach, reach), shake.uniform(-reach, reach))
    return Image.blend(out, Image.new("RGB", image.size, "white"), 0.55 * max(0.0, 1 - t * 5))


def _spin(t, image):
    return _placed(image, 0.03 + 0.97 * _out(t, 2), -1080 * (1 - _out(t, 2)))


def _flash(t, image):
    glare = 1.0 if t < 0.22 else ((1 - t) / 0.78) ** 1.6
    bright = images.ImageEnhance.Brightness(image).enhance(1 + 2.5 * glare)
    return Image.blend(bright, Image.new("RGB", image.size, "white"), glare)


def _wake(t, image):
    # Two groggy blinks before the eyes stay open.
    moments = [(0, 0), (0.18, 0.3), (0.3, 0.02), (0.5, 0.55), (0.62, 0.08), (1, 1.0)]
    for (t0, v0), (t1, v1) in zip(moments, moments[1:]):
        if t <= t1:
            x = (t - t0) / (t1 - t0)
            lid = v0 + (v1 - v0) * x * x * (3 - 2 * x)
            break
    w, h = image.size
    blurred = image.filter(ImageFilter.GaussianBlur(w * 0.022 * (1 - t) ** 1.3))
    tall = h * 0.95 * lid
    hole = (-w * 0.35, h / 2 - tall, w * 1.35, h / 2 + tall)
    return _through(blurred, lambda d: d.ellipse(hole, fill=255) if tall >= 1 else None, w * 0.03 * (1 - t))


def _star(t, image):
    w, h = image.size
    reach = math.hypot(w, h) * 1.35 * t**1.5
    points = []
    for i in range(10):
        radius, angle = reach * (1 if i % 2 == 0 else 0.42), math.pi * i / 5 - math.pi / 2 + t * 0.9
        points.append((w / 2 + radius * math.cos(angle), h / 2 + radius * math.sin(angle)))
    return _through(image, lambda d: d.polygon(points, fill=255))


def _circle(t, image):
    # Opens a little, waits, then opens all the way.
    share = 0.24 * _out(min(1, t / 0.35)) if t < 0.6 else 0.24 + 0.8 * ((t - 0.6) / 0.4) ** 2
    w, h = image.size
    r = math.hypot(w, h) / 2 * share
    return _through(image, lambda d: d.ellipse((w / 2 - r, h / 2 - r, w / 2 + r, h / 2 + r), fill=255))


def _tv(t, image):
    w, h = image.size
    wide = _out(min(1, t / 0.3))
    tall = 0.012 if t < 0.35 else 0.012 + 0.988 * _out((t - 0.35) / 0.65, 2.5)
    glow = max(0.0, 1 - max(0, t - 0.35) / 0.5)
    lit = Image.blend(image, Image.new("RGB", image.size, "white"), glow)
    small = lit.resize((max(1, round(w * wide)), max(1, round(h * tall))))
    out = Image.new("RGB", image.size)
    out.paste(small, ((w - small.width) // 2, (h - small.height) // 2))
    lines = numpy.asarray(out).copy()
    lines[::3] = (lines[::3] * (1 - 0.35 * (1 - t))).astype("uint8")
    return Image.fromarray(lines)


def _glitch(t, image):
    left, chance = 1 - t, random.Random(int(t * 991))
    pixels = numpy.asarray(image)
    h, w = pixels.shape[:2]
    out = pixels.copy()
    split = round(w * 0.045 * left * chance.uniform(0.3, 1))
    out[..., 0], out[..., 2] = numpy.roll(pixels[..., 0], split, 1), numpy.roll(pixels[..., 2], -split, 1)
    for _ in range(round(10 * left)):
        top = chance.randrange(h)
        rows = slice(top, top + max(2, round(h * chance.uniform(0.01, 0.12))))
        out[rows] = numpy.roll(out[rows], round(w * chance.uniform(-0.25, 0.25) * left), 1)
    if chance.random() < 0.25 * left:
        out = 255 - out
    return Image.fromarray(out)


def _drop(t, image):
    # The usual bouncing-ball curve.
    n, x = 7.5625, t
    if x < 1 / 2.75:
        y = n * x * x
    elif x < 2 / 2.75:
        y = n * (x - 1.5 / 2.75) ** 2 + 0.75
    elif x < 2.5 / 2.75:
        y = n * (x - 2.25 / 2.75) ** 2 + 0.9375
    else:
        y = n * (x - 2.625 / 2.75) ** 2 + 0.984375
    return _placed(image, 1, 0, 0, -image.height * (1 - y))


def _peek(t, image):
    if t < 0.4:
        up = 0.22 * _out(t / 0.4)
    elif t < 0.68:
        up = 0.22 + 0.015 * math.sin((t - 0.4) * 45)
    else:
        x = (t - 0.68) / 0.32 - 1
        up = 0.22 + 0.78 * (1 + 2.7 * x**3 + 1.7 * x**2)
    return _placed(image, max(1.0, up), 0, 0, image.height * (1 - min(up, 1.0)))


OPENINGS = {
    "none": ("None", 0, None),
    "boom": ("Vine boom zoom", 0.6, _boom),
    "flash": ("Flashbang", 0.9, _flash),
    "wake": ("Skyrim wake-up", 2.4, _wake),
    "spin": ("Newspaper spin", 1.0, _spin),
    "star": ("Star wipe", 0.9, _star),
    "circle": ("That’s all folks", 1.4, _circle),
    "tv": ("Old TV", 0.8, _tv),
    "glitch": ("Glitch", 0.8, _glitch),
    "drop": ("Drop and bounce", 1.0, _drop),
    "peek": ("Peek from below", 1.5, _peek),
}


# ---------------------------------------------------------------- making


def order(counts: list[int], parts: tuple[Part, ...]) -> list[int]:
    """Which decoded frame to show at each step, given how many frames each part has."""
    steps, first = [], 0
    for count, part in zip(counts, parts):
        run = list(range(first, first + count))
        if part.way == "back":
            run.reverse()
        elif part.way == "bounce":
            run += run[-2:0:-1]  # Without showing either end twice.
        steps += run * part.times
        first += count
    return steps


def _decode(source: media.Source, recipe: Recipe, size: tuple[int, int], folder: Path, runner: Runner, on_progress):
    """Unpack each part at its own speed into one file. Returns it, and how many frames each part has."""
    frame_bytes, counts, whole = size[0] * size[1] * 3, [], folder / "frames.rgb"
    look = media._picture_filters(source, {"width": size[0], "height": size[1], "fps": recipe.fps})
    for index, part in enumerate(recipe.parts):
        raw = folder / f"part{index}.rgb"
        seconds = (part.end - part.start) / part.speed
        args = ["-ss", f"{part.start:.3f}", "-t", f"{part.end - part.start:.3f}", *media.reading(source), "-map", "0:v:0"]
        args += ["-vf", f"setpts=(PTS-STARTPTS)/{part.speed},{look}", "-pix_fmt", "rgb24", "-f", "rawvideo", str(raw)]
        media._run_ffmpeg(runner, args, seconds, lambda f, i=index: on_progress((i + f) / len(recipe.parts)))
        count = raw.stat().st_size // frame_bytes
        if not count:
            raise MediaError(f"Part {index + 1} is empty. Make it a little longer.")
        counts.append(count)
        if len(recipe.parts) == 1:
            return raw, counts
        with raw.open("rb") as part_file, whole.open("ab") as out:
            shutil.copyfileobj(part_file, out, 1 << 20)
        raw.unlink()
    return whole, counts


def make(path: str, source: media.Source | None, recipe: Recipe, target: Path, runner: Runner, on_progress) -> dict:
    """Write a GIF. source is the probed video, or None when path is a picture."""
    still = None
    if source is None:
        still = images._flatten(images._plain(images._open(path)))
        width, height = still.size
    else:
        width, height = source.width, source.height
    ratio = recipe.size / max(width, height)
    if source is not None:
        ratio = min(1.0, ratio)
    size = tuple(max(2, round(side * ratio / 2) * 2) for side in (width, height))
    bar = recipe.bar and recipe.bar.resize((size[0], max(1, round(recipe.bar.height * size[0] / recipe.bar.width))), Image.Resampling.LANCZOS)
    full = (size[0], size[1] + (bar.height if bar else 0))
    label = "Making the GIF"

    with tempfile.TemporaryDirectory(prefix="quickslop-", ignore_cleanup_errors=True) as temp:
        folder = Path(temp)
        if still is not None:
            still = still.resize(size, Image.Resampling.LANCZOS)
            steps = [0] * max(2, round(recipe.length * recipe.fps))
        else:
            frames, counts = _decode(source, recipe, size, folder, runner, lambda f: on_progress(f * 0.35, "Reading the video"))
            steps = order(counts, recipe.parts)
        if len(steps) * full[0] * full[1] * 3 > MOST_BYTES:
            raise MediaError("That GIF is too long for its size. Make it smaller, shorter or less smooth.")

        _, seconds, opening = OPENINGS[recipe.opening]
        opened = min(round(seconds * recipe.fps), round(len(steps) * 0.8))
        packed = folder / "all.rgb"
        strip = bar.tobytes() if bar else b""
        # Read frame by frame, not mapped into memory: Windows can't delete a file that's still mapped.
        with packed.open("wb") as out, open(os.devnull if still else frames, "rb") as unpacked:
            for number, step in enumerate(steps):
                if runner.cancelled:
                    raise media.Cancelled()
                picture = still
                if not still:
                    unpacked.seek(step * size[0] * size[1] * 3)
                    picture = Image.frombytes("RGB", size, unpacked.read(size[0] * size[1] * 3))
                if opening and number < opened:
                    picture = opening(number / opened, picture)
                pixels = picture.tobytes()
                out.write(strip + pixels if recipe.bar_at == "top" else pixels + strip)
                if number % 8 == 0:
                    on_progress(0.35 + 0.2 * number / len(steps), label)

        limit, length, count = int(recipe.limit_mb * MB), len(steps) / recipe.fps, len(steps)
        scale, made, best = 1.0, 0, None  # best is the largest that fits: (size, scale, file).
        if limit:
            on_progress(0.55, "Checking the size")
            likely = _guess(packed, full, count, recipe, folder, runner)
            if likely > limit:
                scale = (limit * 0.95 / likely) ** 0.5
        for attempt in range(8):
            if max(size) * scale < 100:
                break
            trial = folder / f"try{attempt}.gif"
            note = "Too big, making it smaller" if made > limit > 0 else label
            _pack(packed, full, scale, recipe, count, trial, runner, lambda f, n=note: on_progress(0.55 + 0.45 * f, n))
            made = trial.stat().st_size
            if not limit or made < limit:
                if best and best[1] >= scale:
                    break
                again = best is not None
                best = (made, scale, trial)
                if again or scale == 1 or made > limit * 0.82:
                    break
                scale = min(1.0, scale * (limit * 0.94 / made) ** 0.5)  # Room to spare, so go larger once.
            elif best:
                break  # Going larger didn't fit after all.
            else:
                scale *= min(0.95, (limit * 0.95 / made) ** 0.5)
        if not best:
            raise MediaError(f"Couldn't get this GIF under {recipe.limit_mb:g} MB. Make it shorter.")
        made, scale, finished = best
        partial = target.with_name(target.name + ".part")
        partial.write_bytes(finished.read_bytes())
        os.replace(partial, target)
    return {
        "size": made,
        "width": round(full[0] * scale),
        "height": round(full[1] * scale),
        "duration": length,
        "shrunk": scale < 1,
    }


def _guess(raw: Path, full, count: int, recipe: Recipe, folder: Path, runner: Runner) -> float:
    """How big the whole GIF would be, judged from three short stretches of it."""
    run, spots = 10, 3
    if count < run * spots * 2:
        return 0
    frame, starts = full[0] * full[1] * 3, [round((count - run) * (n + 0.5) / spots) for n in range(spots)]
    sizes = []
    for length in (1, run):  # Single pictures first, to tell those apart from what each later frame adds.
        sample = folder / "sample.rgb"
        with raw.open("rb") as source, sample.open("wb") as out:
            for start in starts:
                source.seek(start * frame)
                out.write(source.read(frame * length))
        _pack(sample, full, 1.0, recipe, spots * length, folder / "sample.gif", runner, lambda f: None)
        sizes.append((folder / "sample.gif").stat().st_size)
    first = sizes[0] / spots
    return first + max(0, sizes[1] - sizes[0]) / (spots * (run - 1)) * (count - 1)


def _pack(raw: Path, full, scale: float, recipe: Recipe, count: int, target: Path, runner: Runner, on_progress) -> None:
    """Choose the 256 best colours for the whole GIF, then write it with them."""
    feed = ["-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{full[0]}x{full[1]}", "-r", str(recipe.fps), "-i", str(raw)]
    resize = f"scale={max(2, round(full[0] * scale))}:{max(2, round(full[1] * scale))}:flags=lanczos," if scale < 1 else ""
    palette, length = str(target.with_suffix(".png")), count / recipe.fps
    choose = f"select='not(mod(n,{max(1, count // 60)}))',{resize}palettegen=reserve_transparent=1:stats_mode=full"
    media._run_ffmpeg(runner, [*feed, "-vf", choose, "-update", "1", palette], length, lambda f: on_progress(f * 0.2))
    # A fixed dither pattern keeps still areas still. It halves the file next to the smoother-looking kinds.
    paint = f"[0:v]{resize}null[v];[v][1:v]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle"
    loop = "0" if recipe.forever else "-1"
    media._run_ffmpeg(
        runner, [*feed, "-i", palette, "-lavfi", paint, "-loop", loop, "-f", "gif", str(target)], length,
        lambda f: on_progress(0.2 + f * 0.8),
    )  # fmt: skip


def as_video(path: str, target: Path, runner: Runner) -> None:
    """Turn an animated picture into a video, so its parts can be picked like any other."""
    image = images._open(path)
    with tempfile.TemporaryDirectory(prefix="quickslop-") as temp:
        raw, size, total = Path(temp) / "all.rgb", None, 0
        with raw.open("wb") as out:
            for index in range(image.n_frames):
                image.seek(index)
                frame = images._flatten(images._plain(image.copy()))
                if size is None:
                    size = tuple(max(2, side // 2 * 2) for side in frame.size)
                frame = frame.crop((0, 0, *size))
                shown = max(1, round((image.info.get("duration") or 100) / 20))  # At 50 frames a second.
                total += shown
                if total > 50 * 600:
                    raise MediaError("That animation is over ten minutes long.")
                for _ in range(shown):
                    out.write(frame.tobytes())
        args = ["-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{size[0]}x{size[1]}", "-r", "50", "-i", str(raw)]
        args += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "12", "-pix_fmt", "yuv420p", str(target)]
        media._run_ffmpeg(runner, args, total / 50, lambda f: None)
