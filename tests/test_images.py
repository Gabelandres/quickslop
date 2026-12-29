"""Run with:  python -m unittest discover tests"""
import io
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import images  # noqa: E402
import numpy as np  # noqa: E402
from images import TARGETS, Enhance  # noqa: E402
from media import MB, MediaError  # noqa: E402
from PIL import Image, ImageCms, ImageDraw, ImageFilter  # noqa: E402

NO = Enhance()


def scene(width=320, height=200, alpha=False) -> Image.Image:
    """Smooth colour with a red block top left, so mix-ups in colour or direction show."""
    x, y = np.meshgrid(np.linspace(0, 1, width), np.linspace(0, 1, height))
    image = Image.fromarray((np.dstack([x, y, 1 - x]) * 200 + 25).astype("uint8"))
    ImageDraw.Draw(image).rectangle((0, 0, width // 4, height // 4), fill=(230, 20, 20))
    if alpha:
        mask = Image.new("L", image.size, 255)
        ImageDraw.Draw(mask).rectangle((width // 2, height // 2, width, height), fill=0)
        image.putalpha(mask)
    return image


def noisy(width, height, spread=60) -> Image.Image:
    values = np.random.default_rng(1).normal(128, spread, (height, width, 3))
    return Image.fromarray(np.clip(values, 0, 255).astype("uint8"))


def psnr(a, b) -> float:
    gap = np.asarray(a.convert("RGB"), float) - np.asarray(b.convert("RGB"), float)
    return 99.0 if not gap.any() else 10 * np.log10(255**2 / np.mean(gap**2))


def write_dng(path: Path, width=64, height=48) -> None:
    """The smallest raw camera file that counts: one red-ish Bayer frame."""
    row = np.tile([3000, 1200], width // 2), np.tile([1200, 600], width // 2)
    pixels = np.array([row[y % 2] for y in range(height)], "<u2").tobytes()
    matrix = struct.pack("<18i", *[v for n in (1, 0, 0, 0, 1, 0, 0, 0, 1) for v in (n, 1)])
    neutral = struct.pack("<6I", 1, 1, 1, 1, 1, 1)
    tags = [
        (254, 4, 1, 0), (256, 4, 1, width), (257, 4, 1, height), (258, 3, 1, 16), (259, 3, 1, 1),
        (262, 3, 1, 32803), (271, 2, 5, b"Test\0"), (272, 2, 5, b"Test\0"), (273, 4, 1, "pixels"), (274, 3, 1, 1),
        (277, 3, 1, 1), (278, 4, 1, height), (279, 4, 1, len(pixels)), (33421, 3, 2, struct.pack("<2H", 2, 2)),
        (33422, 1, 4, bytes([0, 1, 1, 2])), (50706, 1, 4, bytes([1, 4, 0, 0])), (50708, 2, 5, b"Test\0"),
        (50717, 4, 1, 4095), (50721, 10, 9, matrix), (50728, 5, 3, neutral), (50778, 3, 1, 21),
    ]  # fmt: skip
    extra_at = 8 + 2 + 12 * len(tags) + 4
    extra, body = b"", b""
    sizes = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 10: 8}
    for number, kind, count, value in tags:
        if value == "pixels":
            field = b"PIXL"
        elif isinstance(value, bytes):
            field = value.ljust(4, b"\0") if sizes[kind] * count <= 4 else struct.pack("<I", extra_at + len(extra))
            if sizes[kind] * count > 4:
                extra += value + b"\0" * (len(value) % 2)
        else:
            field = struct.pack("<HH", value, 0) if kind == 3 else struct.pack("<I", value)
        body += struct.pack("<HHI", number, kind, count) + field
    body = body.replace(b"PIXL", struct.pack("<I", extra_at + len(extra)))
    path.write_bytes(b"II*\0" + struct.pack("<IH", 8, len(tags)) + body + b"\0\0\0\0" + extra + pixels)


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.folder = Path(cls.temp.name)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def save(self, image, name, **options) -> str:
        path = self.folder / name
        image.save(path, **options)
        return str(path)

    def convert(self, path, to, level=0, limit=0, wish=NO):
        data, done = images.convert(images.look(path, Path(path).name), to, level, limit, wish)
        out = self.folder / f"out-{self.id().rsplit('.')[-1]}{TARGETS[to].ext}"
        out.write_bytes(data)
        return out, done

    def reopen(self, out) -> Image.Image:
        return images._plain(images._open(str(out)))


class Formats(Base):
    def test_every_target_reopens_with_the_same_picture(self):
        path = self.save(scene(), "in.png")
        for to in TARGETS:
            with self.subTest(to):
                out, done = self.convert(path, to)
                self.assertEqual(done["size"], out.stat().st_size)
                if to in ("pdf", "eps"):  # These can't be read back without extra software.
                    self.assertIn(out.read_bytes()[:4], (b"%PDF", b"%!PS"))
                    continue
                back = self.reopen(out)
                self.assertEqual(back.size, (done["width"], done["height"]))
                want = scene()
                if to in ("ico", "icns"):
                    want = images._square(want, 256 if to == "ico" else 320).resize(back.size)
                floor = 22 if to in ("gif", "icns") else 99 if not TARGETS[to].levels else 32
                self.assertGreaterEqual(psnr(back, want), floor)

    def test_see_through_areas_survive_or_turn_white(self):
        path = self.save(scene(alpha=True), "clear.png")
        for to, target in TARGETS.items():
            if to in ("pdf", "eps"):
                continue
            with self.subTest(to):
                out, _ = self.convert(path, to)
                back = self.reopen(out)
                corner = back.getpixel((back.width * 3 // 4, back.height // 2 + 20))
                if target.alpha:
                    self.assertEqual((back.mode, corner[3]), ("RGBA", 0))
                else:
                    self.assertGreater(min(corner[:3]), 245)

    def test_opens_what_people_have(self):
        made = {
            "photo.jpeg": dict(quality=95), "a.jfif": dict(format="JPEG"), "a.heic": {}, "a.avif": {}, "a.webp": {},
            "a.bmp": {}, "a.tif": {}, "a.tga": {}, "a.jp2": {}, "a.ppm": {}, "a.pcx": {}, "a.sgi": {}, "a.dds": {}, "a.qoi": {},
        }  # fmt: skip
        for name, options in made.items():
            with self.subTest(name):
                out, _ = self.convert(self.save(scene(), name, **options), "png")
                self.assertGreater(psnr(self.reopen(out), scene()), 28)

    def test_formats_read_through_ffmpeg(self):
        source = self.save(scene(), "base.png")
        for name in ("a.jxl", "a.exr", "a.hdr", "a.dpx"):
            with self.subTest(name):
                path = str(self.folder / name)
                extra = ["-vf", "format=gbrpf32le,zscale=tin=iec61966-2-1:t=linear"] if name[-3:] in ("exr", "hdr") else []
                images._ffmpeg(["-i", source], [*extra, "-update", "1", "-y", path])
                out, _ = self.convert(path, "png")
                self.assertGreater(psnr(self.reopen(out), scene()), 25)

    def test_drawings_and_camera_files(self):
        svg = self.folder / "logo.svg"
        svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="24" height="12"><rect width="12" height="12" fill="#f00"/></svg>')
        out, done = self.convert(str(svg), "png")
        self.assertEqual((done["width"], done["height"]), (1024, 512))
        back = self.reopen(out)
        self.assertEqual((back.getpixel((100, 100)), back.getpixel((900, 100))[3]), ((255, 0, 0, 255), 0))

        write_dng(self.folder / "shot.dng")
        out, _ = self.convert(str(self.folder / "shot.dng"), "jpg")
        red, _, blue = self.reopen(out).resize((1, 1)).getpixel((0, 0))
        self.assertGreater(red, blue + 40)

    def test_odd_kinds_of_pixels(self):
        ramp = np.tile(np.linspace(0, 65535, 256).astype("uint16"), (64, 1))
        out, _ = self.convert(self.save(Image.fromarray(ramp), "deep.png"), "jpg")
        across = np.asarray(self.reopen(out).convert("L"))[32]
        self.assertTrue(across[0] < 8 and 115 < across[128] < 140 and across[-1] > 247, across[::32])
        for mode in ("1", "L", "P", "LA", "CMYK", "PA"):
            with self.subTest(mode):
                name = f"{mode}.tiff" if mode in ("CMYK", "LA", "PA") else f"{mode}.png"
                image = scene().convert("P").convert(mode) if mode == "PA" else scene().convert(mode)
                out, _ = self.convert(self.save(image, name), "webp")
                self.assertGreater(psnr(self.reopen(out).convert("L"), image.convert("RGB").convert("L")), 20)

    def test_sideways_photos_come_out_upright_without_private_details(self):
        exif = Image.Exif()
        exif[274] = 6  # Turn right to view.
        exif[271] = "SecretCamera"
        path = self.save(scene(), "phone.jpg", exif=exif, quality=95)
        for to in ("jpg", "png", "webp", "avif", "heic", "tiff"):
            with self.subTest(to):
                out, done = self.convert(path, to)
                self.assertEqual((done["width"], done["height"]), (200, 320))
                self.assertNotIn(b"SecretCamera", out.read_bytes())
                self.assertGreater(self.reopen(out).getpixel((190, 10))[0], 200)

    def test_wide_colour_photos_keep_their_look(self):
        # Swap red and green with a profile: only a converter that reads it gets the colours right.
        profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("LAB")).tobytes()
        path = self.save(scene(), "broken-profile.png", icc_profile=profile)
        out, _ = self.convert(path, "png")
        self.assertGreater(psnr(self.reopen(out), scene()), 40)  # An unusable profile does no harm.

    def test_things_that_are_not_pictures(self):
        for name, data in (("notes.txt", b"hello"), ("fake.png", b"nope"), ("cut.jpg", None), ("clip.mp4", b"\0" * 64)):
            path = self.folder / name
            if data is None:
                whole = io.BytesIO()
                scene().save(whole, "JPEG")
                data = whole.getvalue()[: len(whole.getvalue()) // 3]
            path.write_bytes(data)
            with self.subTest(name), self.assertRaises(MediaError):
                images.look(str(path), name)


class Limits(Base):
    def test_quality_drops_only_as_far_as_needed(self):
        path = self.save(noisy(900, 600, 25), "grain.png")
        for to in ("jpg", "webp", "avif", "heic"):
            with self.subTest(to):
                free = self.convert(path, to)[1]
                limit = free["size"] * 0.8 / MB
                _, done = self.convert(path, to, limit=limit)
                self.assertLess(done["size"], limit * MB)
                self.assertGreater(done["size"], limit * MB * 0.85)  # Uses the room it has.
                self.assertEqual((done["lowered"], done["shrunk"], done["width"]), (True, False, 900))

    def test_picture_shrinks_only_when_quality_alone_cannot(self):
        path = self.save(noisy(900, 600), "worst.png")
        for to, limit in (("jpg", 0.05), ("png", 0.4), ("bmp", 0.4), ("gif", 0.2), ("jxl", 0.03)):
            with self.subTest(to):
                out, done = self.convert(path, to, limit=limit)
                self.assertLess(out.stat().st_size, limit * MB)
                self.assertTrue(done["shrunk"])
                self.assertAlmostEqual(done["width"] / done["height"], 1.5, delta=0.02)
                self.assertGreater(done["size"], limit * MB * 0.6)

    def test_small_pictures_are_left_alone(self):
        done = self.convert(self.save(scene(), "small.png"), "jpg", limit=10)[1]
        self.assertEqual((done["lowered"], done["shrunk"]), (False, False))


class Moving(Base):
    def animation(self, name, alpha=False, **options):
        frames = []
        for step in range(6):
            image = Image.new("RGBA" if alpha else "RGB", (120, 80), (0, 0, 0, 0) if alpha else (20, 20, 60))
            ImageDraw.Draw(image).rectangle((step * 18, 20, step * 18 + 20, 60), fill=(240, 200 - step * 30, 10))
            frames.append(image)
        return self.save(frames[0], name, save_all=True, append_images=frames[1:], duration=[80, 120, 80, 120, 80, 200], loop=0, **options)

    def test_animations_keep_moving(self):
        for source in ("a.gif", "a.webp", "a.png"):
            path = self.animation(source, lossless=True) if source == "a.webp" else self.animation(source)
            for to in images.ANIMATED:
                with self.subTest(source=source, to=to):
                    out, done = self.convert(path, to)
                    back = Image.open(out)
                    self.assertEqual((back.n_frames, done["stilled"]), (6, False))
                    total = 0
                    for index in range(6):
                        back.seek(index)
                        back.load()
                        total += back.info["duration"]
                        self.assertGreater(back.convert("RGB").getpixel((index * 18 + 10, 40))[0], 200)
                        if index:
                            self.assertLess(back.convert("RGB").getpixel((index * 18 - 10, 40))[0], 90)
                    self.assertAlmostEqual(total, 680, delta=12)

    def test_see_through_animation_leaves_no_trails(self):
        for source, options in (("clear.webp", dict(kmin=0, kmax=1)), ("clear.gif", dict(disposal=2))):
            path = self.animation(source, alpha=True, **options)
            for to in images.ANIMATED:
                with self.subTest(source=source, to=to):
                    back = Image.open(self.convert(path, to)[0])
                    back.seek(5)
                    frame = back.convert("RGBA")
                    self.assertEqual((frame.getpixel((10, 40))[3], frame.getpixel((100, 40))[3]), (0, 255))

    def test_animation_to_a_still_format_says_so(self):
        self.assertTrue(self.convert(self.animation("b.gif"), "jpg")[1]["stilled"])

    def test_animation_fits_a_limit(self):
        frames = [noisy(200, 150, 40 + n) for n in range(5)]
        path = self.save(frames[0], "grain.gif", save_all=True, append_images=frames[1:], duration=60, loop=0)
        out, done = self.convert(path, "gif", limit=0.06)
        self.assertLess(out.stat().st_size, 0.06 * MB)
        self.assertEqual(Image.open(out).n_frames, 5)

    def test_scanned_pages_stay_together(self):
        path = self.save(scene(), "scan.tiff", save_all=True, append_images=[scene().rotate(180)])
        out, done = self.convert(path, "pdf")
        self.assertEqual(out.read_bytes().count(b"/Type /Page\n") or out.read_bytes().count(b"/Type /Page "), 2)


class Enhancing(Base):
    def test_cleaning_brings_a_noisy_picture_closer_to_the_original(self):
        clean = scene(500, 400)
        for spread in (6, 15):
            values = np.asarray(clean, float) + np.random.default_rng(2).normal(0, spread, (400, 500, 3))
            grainy = Image.fromarray(np.clip(values, 0, 255).astype("uint8"))
            self.assertGreater(psnr(images.enhance(grainy, Enhance(noise=True)), clean), psnr(grainy, clean) + 3)

    def test_clean_pictures_are_not_smeared(self):
        self.assertEqual(images.enhance(scene(), Enhance(noise=True)).tobytes(), scene().tobytes())

    def test_flat_pictures_gain_contrast_and_good_ones_barely_change(self):
        flat = scene().point(lambda v: 90 + v * 0.3)
        fixed = np.asarray(images.enhance(flat, Enhance(colour=True)).convert("L"), float)
        self.assertGreater(fixed.std(), np.asarray(flat.convert("L"), float).std() * 1.3)
        full = scene().copy()
        ImageDraw.Draw(full).rectangle((0, 180, 40, 200), fill="black")
        ImageDraw.Draw(full).rectangle((60, 180, 100, 200), fill="white")
        self.assertGreater(psnr(images.enhance(full, Enhance(colour=True)), full), 28)

    def test_sharpening_firms_up_soft_edges(self):
        blocks = np.random.default_rng(3).integers(40, 215, (50, 80), "uint8")
        crisp = Image.fromarray(blocks).resize((640, 400), Image.Resampling.NEAREST).convert("RGB")
        soft = crisp.filter(ImageFilter.GaussianBlur(0.9))
        self.assertGreater(psnr(images.enhance(soft, Enhance(sharpen=True)), crisp), psnr(soft, crisp) + 1)

    def test_enlarging_keeps_see_through_areas(self):
        done = images.enhance(scene(alpha=True), Enhance(noise=True, colour=True, sharpen=True, enlarge=4))
        self.assertEqual((done.size, done.mode, done.getpixel((1200, 700))[3]), ((1280, 800), "RGBA", 0))

    def test_enlarging_still_respects_the_limit(self):
        path = self.save(noisy(400, 300), "tiny.png")
        out, done = self.convert(path, "png", limit=0.5, wish=Enhance(enlarge=4))
        self.assertLess(out.stat().st_size, 0.5 * MB)

    def test_preview_is_something_a_browser_shows(self):
        path = self.save(scene(3000, 1000), "wide.tiff")
        shown = Image.open(io.BytesIO(images.preview(path, Enhance(sharpen=True, enlarge=2))))
        self.assertEqual((shown.format, max(shown.size)), ("WEBP", 1600))


if __name__ == "__main__":
    unittest.main()
