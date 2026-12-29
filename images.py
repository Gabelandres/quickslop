"""Pictures: opening nearly any format, enhancing, and saving in another one under a size limit."""
from __future__ import annotations

import io
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import media
from media import MB, NO_WINDOW, MediaError

LIB = Path(__file__).resolve().parent / "lib"
if str(LIB) not in sys.path:
    sys.path.insert(0, str(LIB))

import numpy  # noqa: E402
import pillow_heif  # noqa: E402
from PIL import Image, ImageCms, ImageDraw, ImageEnhance, ImageFile, ImageFilter, ImageOps, UnidentifiedImageError  # noqa: E402

pillow_heif.register_heif_opener()
Image.init()
Image.MAX_IMAGE_PIXELS = None  # Checked in _open() instead, with a clearer message.
MOST_PIXELS = 260_000_000

# ---------------------------------------------------------------- formats


@dataclass(frozen=True)
class Target:
    name: str
    ext: str
    pillow: str  # Pillow's name for it, or "" when ffmpeg writes it.
    alpha: bool = True
    levels: tuple[int, int, int] | None = None  # Best, high, small. None: always lossless.
    least: int = 0  # Lowest quality the size limit may use before shrinking the picture.
    common: bool = False
    note: str = ""


TARGETS = {
    "jpg": Target("JPG", ".jpg", "JPEG", False, (95, 88, 72), 60, True, "Opens everywhere. See-through areas turn white."),
    "png": Target("PNG", ".png", "PNG", common=True, note="Keeps every pixel and see-through areas, in a bigger file."),
    "webp": Target("WebP", ".webp", "WEBP", True, (94, 85, 70), 55, True, "Small files with see-through areas. Works in Discord."),
    "gif": Target("GIF", ".gif", "GIF", common=True, note="Animations, but only 256 colours."),
    "avif": Target("AVIF", ".avif", "AVIF", True, (85, 70, 50), 40, True, "Smallest files. Some older apps can't open it."),
    "heic": Target("HEIC", ".heic", "HEIF", True, (90, 78, 60), 45, note="What iPhones save. Windows may need an extension."),
    "jxl": Target("JPEG XL", ".jxl", "", True, (96, 88, 72), 55, note="Very small files. Few apps open it yet."),
    "jp2": Target("JPEG 2000", ".jp2", "JPEG2000", True, (48, 42, 36), 30, note="Used in archives and film."),
    "tiff": Target("TIFF", ".tiff", "TIFF", note="Keeps every pixel. Used in print and scanning."),
    "bmp": Target("BMP", ".bmp", "BMP", False, note="Plain and very large. For old programs."),
    "ico": Target("ICO", ".ico", "ICO", note="A Windows icon, up to 256 pixels, padded to a square."),
    "icns": Target("ICNS", ".icns", "ICNS", note="A Mac icon, padded to a square."),
    "pdf": Target("PDF", ".pdf", "PDF", False, (95, 88, 72), 60, note="A page holding the picture."),
    "tga": Target("TGA", ".tga", "TGA", note="Used by game tools."),
    "dds": Target("DDS", ".dds", "DDS", note="Game textures, saved uncompressed."),
    "qoi": Target("QOI", ".qoi", "QOI", note="Keeps every pixel. Few apps open it."),
    "ppm": Target("PPM", ".ppm", "PPM", False, note="Plain and very large. For programmers."),
    "pcx": Target("PCX", ".pcx", "PCX", False, note="For very old programs."),
    "eps": Target("EPS", ".eps", "EPS", False, note="For print layouts."),
}
ANIMATED = {"gif", "webp", "png", "avif"}
PAGED = {"tiff", "pdf"}

CAMERA = set(".dng .cr2 .cr3 .crw .nef .nrw .arw .srf .sr2 .raf .orf .rw2 .rwl .pef .srw .x3f .3fr .erf .kdc .mrw".split())
VECTOR = {".svg", ".svgz"}
_LINEAR = ["-vf", "zscale=tin=linear:t=iec61966-2-1"]  # These store light, not screen brightness.
# Formats only ffmpeg reads, with what each needs to look right. A fixed list,
# because ffmpeg would otherwise happily "open" text files and videos too.
VIA_FFMPEG = {
    ".jxl": [], ".exr": _LINEAR, ".hdr": _LINEAR, ".dpx": [], ".pfm": _LINEAR,
    ".jls": [], ".xwd": [], ".sun": [], ".ras": [], ".qoi": [], ".psd": [],
}  # fmt: skip
NOT_PICTURES = {".pdf", ".mpg", ".mpeg", ".h5", ".hdf", ".grib", ".bufr"}


def readable() -> list[str]:
    known = {ext for ext in Image.registered_extensions() if ext not in NOT_PICTURES}
    return sorted(known | CAMERA | VECTOR | set(VIA_FFMPEG))


def targets() -> list[dict]:
    return [
        {"id": key, "name": t.name, "common": t.common, "note": t.note, "lossy": bool(t.levels),
         "moves": key in ANIMATED}  # fmt: skip
        for key, t in TARGETS.items()
    ]


# ---------------------------------------------------------------- opening


def _ffmpeg(before: list[str], after: list[str], data: bytes | None = None) -> bytes:
    result = subprocess.run(
        [media.FFMPEG, "-hide_banner", "-v", "error", "-protocol_whitelist", "file,pipe", *before, *after],
        input=data,
        capture_output=True,
        creationflags=NO_WINDOW,
        timeout=180,
        **({} if data is not None else {"stdin": subprocess.DEVNULL}),
    )
    if result.returncode:
        detail = result.stderr.decode("utf-8", "replace").strip().splitlines()
        raise MediaError(f"ffmpeg couldn't handle this picture: {(detail or ['no details'])[-1][:200]}")
    return result.stdout


def _open(path: str) -> Image.Image:
    """Open any supported file. Multi-frame files come back unread, on their first frame."""
    ext = Path(path).suffix.lower()
    try:
        if ext in VECTOR:
            return _open_svg(path)
        if ext in CAMERA:
            import rawpy

            with rawpy.imread(path) as raw:
                return Image.fromarray(raw.postprocess(use_camera_wb=True, output_bps=8))
        if ext in VIA_FFMPEG and ext not in (".qoi", ".psd"):
            png = _ffmpeg(["-i", path], [*VIA_FFMPEG[ext], "-frames:v", "1", "-f", "image2pipe", "-c:v", "png", "pipe:1"])
            return Image.open(io.BytesIO(png))
        image = Image.open(path)
        if image.format in ("PDF", "MPEG"):
            raise UnidentifiedImageError
    except MediaError:
        raise
    except UnidentifiedImageError:
        raise MediaError("That isn't a picture Quickslop can read.") from None
    except Exception as problem:  # noqa: BLE001 - every library has its own error types
        raise MediaError(f"That picture seems to be damaged: {str(problem)[:160] or type(problem).__name__}") from None
    if image.width * image.height > MOST_PIXELS:
        raise MediaError(f"That picture is {image.width}×{image.height}, which is too large to open safely.")
    return image


def _open_svg(path: str) -> Image.Image:
    import resvg_py

    image = Image.open(io.BytesIO(bytes(resvg_py.svg_to_bytes(svg_path=path))))
    longest = max(image.size)
    if longest < 1024:  # Drawings have no fixed size, so don't turn small ones into tiny pictures.
        image = Image.open(io.BytesIO(bytes(resvg_py.svg_to_bytes(svg_path=path, zoom=1024 / longest))))
    return image


_SRGB = ImageCms.createProfile("sRGB")


def _plain(image: Image.Image) -> Image.Image:
    """Turn any kind of picture into upright, 8-bit, sRGB, RGB or RGBA."""
    try:
        image.load()  # Until now only the header was read.
    except Exception as problem:  # noqa: BLE001
        if image.format == "EPS":
            raise MediaError("Opening EPS files needs Ghostscript, which isn't installed.") from None
        raise MediaError(f"That picture seems to be damaged: {str(problem)[:160]}") from None
    profile = image.info.get("icc_profile")
    see_through = image.mode in ("RGBA", "LA", "PA", "La", "RGBa") or "transparency" in image.info
    image = ImageOps.exif_transpose(image)
    if image.mode.startswith("I;16"):
        image = Image.fromarray((numpy.asarray(image) >> 8).astype("uint8"))
    elif image.mode in ("I", "F"):
        values = numpy.nan_to_num(numpy.asarray(image, dtype="float32"))
        top = float(values.max())
        scale = 1 if 1 < top <= 255 else 255 / 65535 if 255 < top <= 65535 else 255 / (top or 1)
        image = Image.fromarray(numpy.clip(values * scale, 0, 255).astype("uint8"))

    alpha = image.convert("RGBA").getchannel("A") if see_through else None
    if profile:
        try:
            source = ImageCms.ImageCmsProfile(io.BytesIO(profile))
            if "srgb" not in ImageCms.getProfileDescription(source).lower():
                base = image if image.mode in ("RGB", "L", "CMYK") else image.convert("RGB")
                image = ImageCms.profileToProfile(base, source, _SRGB, outputMode="RGB")
        except (ImageCms.PyCMSError, OSError, ValueError):
            pass  # A broken profile is ignored, as browsers do.
    image = image.convert("RGB")
    if alpha is not None and alpha.getextrema()[0] < 255:
        image.putalpha(alpha)
    image.info = {}
    return image


@dataclass
class Picture:
    path: str
    name: str
    kind: str  # Its format, for people.
    width: int
    height: int
    size: int
    frames: int
    moves: bool  # An animation, rather than one picture or a set of pages.


def look(path: str, name: str) -> Picture:
    image = _open(path)
    frames = getattr(image, "n_frames", 1)
    kind = Path(name).suffix.lstrip(".").upper() or (image.format or "")
    kind = {"JPEG": "JPG", "TIF": "TIFF", "HEIF": "HEIC", "JFIF": "JPG"}.get(kind, kind)
    moves = frames > 1 and image.format in ("GIF", "WEBP", "PNG", "AVIF")
    if frames > 1 and image.format not in ("GIF", "WEBP", "PNG", "AVIF", "TIFF"):
        frames = 1  # Icons and layered files hold variants of one picture.
    upright = _plain(image)
    return Picture(path, name, kind, upright.width, upright.height, Path(path).stat().st_size, frames, moves)


# ---------------------------------------------------------------- enhancing


@dataclass(frozen=True)
class Enhance:
    noise: bool = False
    colour: bool = False
    sharpen: bool = False
    enlarge: int = 1
    method: str = "stretch"  # How to enlarge: stretch, or one of upscale.MODELS.

    @property
    def active(self) -> bool:
        return self.noise or self.colour or self.sharpen or self.enlarge > 1


def noise_level(image: Image.Image) -> float:
    """Spread of the noise, out of 255. The median ignores most real detail."""
    w, h = image.size
    side = 1400
    box = (max(0, (w - side) // 2), max(0, (h - side) // 2), min(w, (w + side) // 2), min(h, (h + side) // 2))
    grey = numpy.asarray(image.crop(box).convert("L"), dtype="float32")
    if min(grey.shape) < 4:
        return 0.0
    detail = (grey[:-1, :-1] - grey[1:, :-1] - grey[:-1, 1:] + grey[1:, 1:]) / 2
    return float(numpy.median(numpy.abs(detail)) / 0.6745)


def _clean(image: Image.Image, whole: Image.Image) -> Image.Image:
    level = noise_level(whole)
    if level < 3.0:
        return image  # Fine texture alone reads as 2 or so. Smoothing it would only cost detail.
    strength = min(20.0, level * 0.62)  # Fitted to real frames with known noise added.
    size = f"{image.width}x{image.height}"
    out = _ffmpeg(
        ["-f", "rawvideo", "-pix_fmt", "rgb24", "-s", size, "-i", "pipe:0"],
        ["-vf", f"format=gbrp,nlmeans=s={strength:.2f}:p=5:r=11", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"],
        image.tobytes(),
    )
    return Image.frombytes("RGB", image.size, out)


def _fix_colour(image: Image.Image, whole: Image.Image) -> Image.Image:
    """Stretch flat contrast and ease a colour cast, gently. Pictures that are fine barely change."""
    small = whole.copy()
    small.thumbnail((800, 800))

    def ends(band: Image.Image) -> tuple[float, float]:
        values = numpy.asarray(band)
        return float(numpy.percentile(values, 0.4)), float(numpy.percentile(values, 99.6))

    low, high = ends(small.convert("L"))
    table: list[int] = []
    for band in small.split():
        own_low, own_high = ends(band)
        # Mostly one shared stretch, so moody lighting keeps its colour.
        start = min(48.0, low * 0.7 + own_low * 0.3)
        stop = max(176.0, high * 0.7 + own_high * 0.3)
        table += [round(min(255.0, max(0.0, (v - start) * 255 / (stop - start)))) for v in range(256)]
    return ImageEnhance.Color(image.point(table)).enhance(1.06)


def _sharpen(image: Image.Image, radius: float) -> Image.Image:
    """Sharpens brightness only, which avoids coloured fringes."""
    light, blue, red = image.convert("YCbCr").split()
    light = light.filter(ImageFilter.UnsharpMask(radius=radius, percent=80, threshold=2))
    return Image.merge("YCbCr", (light, blue, red)).convert("RGB")


def enhance(image: Image.Image, wish: Enhance, stop=lambda: None, on_progress=lambda _: None,
            whole: Image.Image | None = None) -> Image.Image:
    """Give the whole picture along with a part of one, so that the part gets the same treatment."""
    if not wish.active:
        return image
    whole = (whole or image).convert("RGB")
    alpha = image.getchannel("A") if image.mode == "RGBA" else None
    image = image.convert("RGB")
    if wish.noise:
        image = _clean(image, whole)
    if wish.colour:
        image = _fix_colour(image, whole)
    if wish.enlarge > 1:
        size = (image.width * wish.enlarge, image.height * wish.enlarge)
        if size[0] * size[1] > MOST_PIXELS / 2:
            raise MediaError(f"Enlarging to {size[0]}×{size[1]} is too much. Choose a smaller size.")
        if wish.method == "stretch":
            image = image.resize(size, Image.Resampling.LANCZOS)
            alpha = alpha and alpha.resize(size, Image.Resampling.LANCZOS)
        else:
            import upscale

            if alpha:
                image.putalpha(alpha)
            image = upscale.enlarge(image, wish.enlarge, wish.method, stop, on_progress)
            if alpha:
                alpha = image.getchannel("A") if image.mode == "RGBA" else None
                image = image.convert("RGB")
    if wish.sharpen:
        image = _sharpen(image, 1.2 * (wish.enlarge if wish.method == "stretch" else 1))
    if alpha:
        image.putalpha(alpha)
    return image


# ---------------------------------------------------------------- saving


def _flatten(image: Image.Image) -> Image.Image:
    if image.mode != "RGBA":
        return image
    paper = Image.new("RGB", image.size, "white")
    paper.paste(image, mask=image.getchannel("A"))
    return paper


def _square(image: Image.Image, most: int) -> Image.Image:
    image = image.convert("RGBA")
    if max(image.size) > most:
        image.thumbnail((most, most), Image.Resampling.LANCZOS)
    side = max(image.size)
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    canvas.paste(image, ((side - image.width) // 2, (side - image.height) // 2))
    return canvas


def _for_gif(image: Image.Image) -> Image.Image:
    """256 colours chosen for this picture, one of them kept for see-through pixels."""
    if image.mode != "RGBA":
        return image.quantize(256, Image.Quantize.MEDIANCUT, dither=Image.Dither.FLOYDSTEINBERG)
    out = image.convert("RGB").quantize(255, Image.Quantize.MEDIANCUT, dither=Image.Dither.FLOYDSTEINBERG)
    hidden = image.getchannel("A").point(lambda a: 255 if a < 128 else 0)
    out.paste(255, mask=hidden)
    out.info["transparency"] = 255
    return out


def _options(to: str, quality: int) -> dict:
    return {
        "jpg": dict(quality=quality, optimize=True, progressive=True, subsampling=0 if quality >= 85 else 2),
        "png": dict(optimize=True),
        "webp": dict(quality=quality, method=5),
        "avif": dict(quality=quality, speed=6),
        "heic": dict(quality=quality),
        "jp2": dict(quality_mode="dB", quality_layers=[quality], irreversible=True),
        "tiff": dict(compression="tiff_adobe_deflate"),
        "pdf": dict(quality=quality, resolution=150),
    }.get(to, {})


def _encode(frames, to: str, quality: int, times: list[int], loop: int | None) -> bytes:
    """frames is an iterable of plain pictures, read one at a time to spare memory."""
    target = TARGETS[to]

    def fit(image: Image.Image) -> Image.Image:
        if to == "ico":
            return _square(image, 256)
        if to == "icns":
            return _square(image, 1024)
        if to == "gif":
            return _for_gif(image)
        return image if target.alpha else _flatten(image)

    frames = iter(frames)
    first = fit(next(frames))
    if to == "jxl":
        return _encode_jxl(first, quality)
    options = _options(to, quality)
    if to == "ico":
        options["sizes"] = [(s, s) for s in (16, 24, 32, 48, 64, 128, 256) if s <= first.width] or [first.size]
    if len(times) > 1:
        options |= dict(save_all=True, append_images=(fit(frame) for frame in frames))
        if to == "png":
            options["append_images"] = list(options["append_images"])  # Read twice while saving.
        if to in ANIMATED:
            options["duration"] = times
            if loop is not None:
                options["loop"] = loop
        if to in ("gif", "png"):
            options["disposal"] = 2 if to == "gif" else 1
            options.pop("optimize", None)
    # Pillow guesses how large a JPEG gets, and very detailed pictures overrun the guess.
    ImageFile.MAXBLOCK = max(ImageFile.MAXBLOCK, first.width * first.height * 4 + 65536)
    out = io.BytesIO()
    first.save(out, target.pillow, **options)
    return out.getvalue()


def _encode_jxl(image: Image.Image, quality: int) -> bytes:
    pixels = "rgba" if image.mode == "RGBA" else "rgb24"
    distance = 0 if quality >= 100 else 0.1 + (100 - quality) * 0.09
    with tempfile.TemporaryDirectory(prefix="quickslop-") as folder:
        target = Path(folder) / "out.jxl"
        _ffmpeg(
            ["-f", "rawvideo", "-pix_fmt", pixels, "-s", f"{image.width}x{image.height}", "-i", "pipe:0"],
            ["-frames:v", "1", "-c:v", "libjxl", "-distance", f"{distance:.2f}", "-update", "1", str(target)],
            image.tobytes(),
        )
        return target.read_bytes()


def convert(picture: Picture, to: str, level: int, limit_mb: float, wish: Enhance, stop=lambda: None,
            on_progress=lambda _: None) -> tuple[bytes, dict]:
    """Returns the finished file, and what was done to make it.

    A size limit first lowers quality, as little as possible, and only shrinks
    the picture once quality would start to show. stop() may raise to cancel.
    """
    target = TARGETS[to]
    source = _open(picture.path)
    many = picture.frames > 1 and to in (ANIMATED if picture.moves else PAGED)
    limit = int(limit_mb * MB) if limit_mb else 0
    times, loop = [0], None
    if many:
        loop = source.info.get("loop")
        times = []
        for index in range(picture.frames):
            source.seek(index)
            source.load()  # Some formats only learn a frame's time once it's read.
            times.append(int(source.info.get("duration") or 100))
    else:
        still = enhance(_plain(source), wish, stop, on_progress)
    full = (picture.width, picture.height) if many else still.size

    def frames(scale: float):
        size = tuple(max(1, round(side * scale)) for side in full)
        for index in range(len(times)):
            stop()
            if many:
                source.seek(index)
                image = _plain(source.copy())
            else:
                image = still
            yield image if scale == 1 else image.resize(size, Image.Resampling.LANCZOS)

    best = target.levels[level] if target.levels else 100

    def attempt(scale: float, quality: int) -> bytes:
        stop()
        return _encode(frames(scale), to, quality, times, loop)

    def highest_quality(scale: float, low: int, high: int) -> tuple[bytes, int] | None:
        found = None
        while low <= high:
            middle = (low + high) // 2
            tried = attempt(scale, middle)
            if len(tried) < limit:
                found, low = (tried, middle), middle + 1
            else:
                high = middle - 1
        return found

    scale, quality = 1.0, best
    data = attempt(scale, quality)
    if limit and len(data) >= limit:
        found = highest_quality(1.0, target.least, best - 1) if target.levels else None
        if found:
            data, quality = found
        else:
            quality = target.least if target.levels else best
            too_big = 1.0
            data = attempt(scale, quality) if target.levels else data
            for _ in range(12):
                if len(data) < limit:
                    break
                too_big = scale
                scale *= min(0.97, (limit / len(data)) ** 0.5)
                data = attempt(scale, quality)
            # That can overshoot, so win back size first, then quality.
            for _ in range(3):
                middle = (scale + too_big) / 2
                if len(data) >= limit * 0.93 or too_big / scale < 1.02:
                    break
                tried = attempt(middle, quality)
                if len(tried) < limit:
                    data, scale = tried, middle
                else:
                    too_big = middle
            if target.levels and len(data) < limit * 0.93:
                data, quality = highest_quality(scale, quality + 1, best) or (data, quality)
    if limit and len(data) >= limit:
        raise MediaError(f"Couldn't get this under {limit_mb:g} MB as {target.name}. Try JPG or WebP.")

    size = tuple(max(1, round(side * scale)) for side in full)
    if to in ("ico", "icns"):
        side = min(256, max(size)) if to == "ico" else 1024  # Mac icons always hold every size.
        size = (side, side)
    return data, {
        "width": size[0],
        "height": size[1],
        "size": len(data),
        "shrunk": scale < 1,
        "lowered": bool(target.levels) and quality < best,
        "stilled": picture.moves and not many,
        "untouched": many and wish.active,  # Enhancing is only for still pictures.
        "format": target.name,
    }


# ---------------------------------------------------------------- showing


def preview(path: str, wish: Enhance = Enhance(), most: int = 1600) -> bytes:
    """A version any browser can show, with the enhancements applied."""
    image = _plain(_open(path))
    if max(image.size) > most:
        image.thumbnail((most, most), Image.Resampling.LANCZOS)
    if wish.enlarge > 1 and max(image.size) * wish.enlarge > most * 1.5:
        wish = Enhance(wish.noise, wish.colour, wish.sharpen)  # Too big to tell apart on screen.
    image = enhance(image, wish)
    return _for_window(image)


def closeup(path: str, wish: Enhance, part: tuple[float, float, float, float], stop=lambda: None) -> bytes:
    """One part of the picture, given as shares of its size, with the enhancements applied."""
    whole = _plain(_open(path))
    box = [round(share * side) for share, side in zip(part, whole.size * 2)]
    box = (box[0], box[1], max(box[2], box[0] + 1), max(box[3], box[1] + 1))
    return _for_window(enhance(whole.crop(box), wish, stop, whole=whole))


def _for_window(image: Image.Image) -> bytes:
    out = io.BytesIO()
    image.save(out, "WEBP", quality=92, method=1)
    return out.getvalue()
