"""AI enlarging: runs Real-ESRGAN on the graphics card, which redraws fine detail as a picture grows."""
from __future__ import annotations

import ctypes
import math
import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import numpy
from PIL import Image

from media import NO_WINDOW, MediaError, tool_places

EXE = next((p / "realesrgan-ncnn-vulkan.exe" for p in tool_places("upscaler") if (p / "realesrgan-ncnn-vulkan.exe").is_file()), None)
# Each model, and how much of the original's own texture to put back. The photo
# model smooths grass and skin too far. Drawings are meant to be smooth.
MODELS = {"photo": ("realesrgan-x4plus", 0.5), "drawing": ("realesrgan-x4plus-anime", 0.0)}
TIMES = 4  # Both models only do 4 times. For 2 times, that's made and then halved.
BLOCK, MARGIN = 1024, 16  # Big pictures go in overlapping blocks, which keeps memory use steady.
LEAST = 32  # Graphics cards have crashed on blocks only a few pixels high, so those are padded.
TINY = 24  # There's nothing to redraw in a picture this thin, and the models get its colours wrong.
WRONG = 24  # Average difference from the original, out of 255, that means a broken result.


def ready() -> bool:
    """Graphics drivers bring Vulkan along. Without it the program can't even start."""
    if EXE is None:
        return False
    try:
        ctypes.WinDLL("vulkan-1.dll")
        return True
    except (OSError, AttributeError):
        return False


def enlarge(image: Image.Image, times: int, kind: str, stop=lambda: None, on_progress=lambda _: None) -> Image.Image:
    """Enlarge an RGB or RGBA picture 2 or 4 times. stop() may raise to cancel."""
    if not EXE:
        raise MediaError("The AI upscaler is missing. Choose Simple stretch instead.")
    width, height = image.size
    if min(width, height) < TINY:
        return image.resize((width * times, height * times), Image.Resampling.LANCZOS)
    alpha = image.getchannel("A") if image.mode == "RGBA" else None
    if alpha and alpha.getextrema() == (255, 255):
        alpha = None
    layers = [_fill_hidden(image) if alpha else image.convert("RGB")]
    if alpha:
        layers.append(Image.merge("RGB", [alpha] * 3))  # Enlarged the same way, so edges stay crisp.
    boxes = [
        (left, top, min(left + BLOCK, width), min(top + BLOCK, height))
        for top in range(0, height, BLOCK)
        for left in range(0, width, BLOCK)
    ]
    done = [Image.new("RGB", (width * times, height * times)) for _ in layers]
    with tempfile.TemporaryDirectory(prefix="quickslop-") as folder:
        work, places = Path(folder), []
        (work / "in").mkdir()
        (work / "out").mkdir()
        for layer, picture in enumerate(layers):
            for box in boxes:
                stop()
                around = (max(0, box[0] - MARGIN), max(0, box[1] - MARGIN), min(width, box[2] + MARGIN), min(height, box[3] + MARGIN))
                _padded(picture.crop(around)).save(work / "in" / f"{len(places):04}.png", compress_level=1)
                places.append((layer, box, around))
        _run(work, MODELS[kind][0], len(places), stop, lambda f: on_progress(f * 0.95))
        for index, (layer, box, around) in enumerate(places):
            stop()
            source = layers[layer].crop(around)
            piece = _finish(source, work / "out" / f"{index:04}.png", times, MODELS[kind][1] if layer == 0 else 0.0)
            x, y = (box[0] - around[0]) * times, (box[1] - around[1]) * times
            piece = piece.crop((x, y, x + (box[2] - box[0]) * times, y + (box[3] - box[1]) * times))
            done[layer].paste(piece, (box[0] * times, box[1] * times))
            on_progress(0.95 + 0.05 * (index + 1) / len(places))
    if alpha:
        # Fully solid and fully clear areas come back very slightly off.
        clear = done[1].getchannel("G").point([round(min(255, max(0, (v - 8) * 255 / 239))) for v in range(256)])
        done[0].putalpha(clear)
    return done[0]


def _fill_hidden(image: Image.Image) -> Image.Image:
    """See-through areas often hide black, which would leave a dark rim. Spread the nearby colours into them."""
    values = numpy.asarray(image, dtype="float32")
    shown = values[..., 3:] / 255
    colour = Image.fromarray((values[..., :3] * shown).round().astype("uint8"))
    radius = 6
    spread = numpy.asarray(colour.reduce(radius).resize(image.size, Image.Resampling.BILINEAR), dtype="float32")
    weight = numpy.asarray(image.getchannel("A").reduce(radius).resize(image.size, Image.Resampling.BILINEAR), dtype="float32")[..., None] / 255
    near = numpy.where(weight > 0.01, spread / numpy.maximum(weight, 0.01), values[..., :3])
    return Image.fromarray(numpy.where(shown > 0, values[..., :3], near).clip(0, 255).astype("uint8"))


def _padded(image: Image.Image) -> Image.Image:
    right, below = max(0, LEAST - image.width), max(0, LEAST - image.height)
    if not (right or below):
        return image
    return Image.fromarray(numpy.pad(numpy.asarray(image), ((0, below), (0, right), (0, 0)), mode="edge"))


def _run(work: Path, model: str, count: int, stop, on_progress) -> None:
    command = [str(EXE), "-i", str(work / "in"), "-o", str(work / "out"), "-m", str(EXE.parent / "models")]
    command += ["-n", model, "-s", str(TIMES), "-f", "png", "-j", "1:1:2"]
    try:
        proc = subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW,
        )  # fmt: skip
    except OSError as problem:
        raise MediaError(f"The AI upscaler couldn't start: {problem}") from None
    seen = {"block": 0, "at": 0.0, "log": ""}

    def listen() -> None:
        for line in proc.stderr:
            if match := re.match(r"\s*([\d.]+)%", line):
                now = float(match[1]) / 100
                if now == 0:
                    seen["block"] += 1
                seen["at"] = now
            else:
                seen["log"] = (seen["log"] + line)[-3000:]

    reader = threading.Thread(target=listen, daemon=True)
    reader.start()
    try:
        while proc.poll() is None:
            stop()
            on_progress(min(1.0, max(0.0, (seen["block"] - 1 + seen["at"]) / count)))
            time.sleep(0.08)
        reader.join(5)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        if not reader.is_alive():
            proc.stderr.close()
    if proc.returncode or "failed" in seen["log"] or len(list((work / "out").iterdir())) < count:
        print("The AI upscaler failed:", proc.returncode, seen["log"], flush=True)
        raise _trouble()


def _trouble() -> MediaError:
    return MediaError("The AI upscaler didn't work on this PC's graphics card. Try again, or choose Simple stretch.")


def _finish(source: Image.Image, made: Path, times: int, texture: float) -> Image.Image:
    """Check one enlarged block against its source, put some texture back, and bring it to size."""
    with Image.open(made) as opened:
        big = opened.convert("RGB").crop((0, 0, source.width * TIMES, source.height * TIMES))
    made.unlink()
    before = numpy.asarray(source, dtype="float32")
    gap = before - numpy.asarray(big.resize(source.size, Image.Resampling.BOX), dtype="float32")
    if not math.isfinite(gap.mean()) or numpy.abs(gap).mean() > WRONG:
        raise _trouble()  # It can report success and still hand back a scrambled picture.
    size = (source.width * times, source.height * times)
    if big.size != size:
        big = big.resize(size, Image.Resampling.LANCZOS)
    if not texture:
        return big
    out = numpy.empty((size[1], size[0], 3), dtype="uint8")
    whole = numpy.asarray(big)
    for band in range(3):
        back = numpy.asarray(Image.fromarray(gap[..., band]).resize(size, Image.Resampling.BICUBIC))
        out[..., band] = (whole[..., band] + texture * back + 0.5).clip(0, 255)
    return Image.fromarray(out)
