"""Run with:  python -m unittest discover tests"""
import base64
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import gifs  # noqa: E402
import media  # noqa: E402
import numpy as np  # noqa: E402
from gifs import Part, Recipe  # noqa: E402
from media import MB, MediaError, Runner  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402


class Gifs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.folder = Path(cls.temp.name)
        # Four seconds going from black to white, so brightness tells the time.
        cls.video = str(cls.folder / "clock.mp4")
        media._run_ffmpeg(Runner(), ["-f", "lavfi", "-i", "color=black:s=320x180:r=30:d=4", "-vf",
                          "geq=lum='clip(16+T*55,16,235)':cb=128:cr=128", "-c:v", "libx264", "-crf", "8", cls.video], 4, lambda f: None)  # fmt: skip
        cls.source = media.probe(cls.video)
        picture = Image.new("RGB", (300, 200), (30, 90, 200))
        ImageDraw.Draw(picture).rectangle((0, 0, 60, 60), fill=(250, 60, 20))
        cls.picture = str(cls.folder / "pic.png")
        picture.save(cls.picture)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def make(self, recipe, video=True):
        target = self.folder / f"{self.id().rsplit('.')[-1]}.gif"
        done = gifs.make(self.video if video else self.picture, self.source if video else None, recipe, target, Runner(), lambda f, label: None)
        gif = Image.open(io.BytesIO(target.read_bytes()))
        frames, total = [], 0
        for index in range(gif.n_frames):
            gif.seek(index)
            frames.append(np.asarray(gif.convert("RGB")).copy())
            total += gif.info["duration"] / 1000
        self.assertEqual(done["size"], target.stat().st_size)
        self.assertAlmostEqual(total, done["duration"], delta=0.12)
        return frames, done, gif

    def seconds_shown(self, frames):
        """Which moment of the video each frame shows."""
        return [round((float(f[-40:, :, 1].mean()) * 219 / 255) / 55, 2) for f in frames]

    def test_speed_changes_length_not_content(self):
        for speed, want in ((0.5, 4.0), (1, 2.0), (4, 0.5)):
            with self.subTest(speed):
                frames, done, _ = self.make(Recipe(parts=(Part(1, 3, speed),), size=320))
                self.assertAlmostEqual(done["duration"], want, delta=0.1)
                shown = self.seconds_shown(frames)
                self.assertAlmostEqual(shown[0], 1, delta=0.15)
                self.assertAlmostEqual(shown[-1], 3, delta=0.25)

    def test_directions_and_repeats(self):
        back = self.seconds_shown(self.make(Recipe(parts=(Part(1, 3, way="back"),), size=320))[0])
        self.assertGreater(back[0], back[len(back) // 2])
        self.assertGreater(back[len(back) // 2], back[-1])
        bounce = self.seconds_shown(self.make(Recipe(parts=(Part(1, 2, way="bounce"),), size=320))[0])
        self.assertAlmostEqual(max(bounce), bounce[len(bounce) // 2], delta=0.15)
        self.assertAlmostEqual(bounce[0], bounce[-1], delta=0.15)
        thrice = self.seconds_shown(self.make(Recipe(parts=(Part(0, 1, times=3),), size=320))[0])
        restarts = sum(b < a - 0.5 for a, b in zip(thrice, thrice[1:]))
        self.assertEqual(restarts, 2)

    def test_parts_play_in_the_order_given(self):
        frames, done, _ = self.make(Recipe(parts=(Part(3, 3.5), Part(0.5, 1, 0.5), Part(2, 2.5, 2)), size=320))
        shown = self.seconds_shown(frames)
        self.assertAlmostEqual(done["duration"], 0.5 + 1 + 0.25, delta=0.1)
        self.assertGreater(shown[0], 2.8)
        self.assertLess(shown[len(shown) // 2], 1.2)
        self.assertAlmostEqual(shown[-1], 2.4, delta=0.3)

    def test_caption_bar_goes_where_asked_and_stays_put(self):
        bar = Image.new("RGB", (640, 120), "white")
        ImageDraw.Draw(bar).rectangle((200, 40, 440, 80), fill="black")
        for place in ("top", "bottom"):
            for opening in ("none", "drop"):
                with self.subTest(place=place, opening=opening):
                    frames, done, gif = self.make(Recipe(length=1.5, size=320, bar=bar, bar_at=place, opening=opening), video=False)
                    self.assertEqual(gif.size, (320, 214 + 60))
                    for frame in frames:
                        strip = frame[:60] if place == "top" else frame[-60:]
                        self.assertGreater(strip[5:15].min(), 245)
                        self.assertLess(strip[25:35, 110:210].max(), 12)

    def test_picture_length_openings_and_looping(self):
        for name in gifs.OPENINGS:
            with self.subTest(name):
                frames, done, gif = self.make(Recipe(length=3, size=320, opening=name), video=False)
                self.assertAlmostEqual(done["duration"], 3, delta=0.05)
                self.assertLess(abs(frames[-1][100:, 200:].astype(int) - (30, 90, 200)).max(), 12)
                if name != "none":
                    self.assertGreater(np.abs(frames[0].astype(int) - frames[-1]).mean(), 4)
                self.assertEqual(gif.info.get("loop"), 0)
        self.assertNotIn("loop", self.make(Recipe(length=1, size=320, forever=False), video=False)[2].info)

    def test_nothing_is_left_behind(self):
        spare = self.folder / "spare"
        spare.mkdir()
        with mock.patch.object(tempfile, "tempdir", str(spare)):
            self.make(Recipe(parts=(Part(0, 1), Part(2, 3)), size=320))
            self.make(Recipe(length=0.5, size=320), video=False)
            for moment in (0.1, 0.4, 0.7):  # Cancelled while unpacking, while drawing and while encoding.
                runner = Runner()
                with self.subTest(moment), self.assertRaises(media.Cancelled):
                    gifs.make(self.video, self.source, Recipe(parts=(Part(0, 4, 0.25),), size=320, opening="wake"), self.folder / "no.gif",
                              runner, lambda f, label, r=runner, m=moment: f >= m and r.cancel())  # fmt: skip
            self.assertEqual(list(spare.iterdir()), [])
        self.assertEqual(list(self.folder.glob("no.gif*")), [])

    def test_a_limit_is_kept_by_shrinking(self):
        noise = np.random.default_rng(1).integers(0, 255, (300, 400, 3), "uint8")
        Image.fromarray(noise).save(self.folder / "noise.png")
        target = self.folder / "small.gif"
        done = gifs.make(str(self.folder / "noise.png"), None, Recipe(length=1, size=480, limit_mb=0.15), target, Runner(), lambda f, label: None)
        self.assertLess(target.stat().st_size, 0.15 * MB)
        self.assertTrue(done["shrunk"])

    def test_small_videos_are_not_blown_up_but_pictures_are(self):
        self.assertEqual(self.make(Recipe(parts=(Part(0, 0.5),), size=800))[1]["width"], 320)
        self.assertEqual(self.make(Recipe(length=0.5, size=800), video=False)[1]["width"], 800)

    def test_animated_pictures_become_usable_videos(self):
        frames = [Image.new("RGB", (101, 61), (n * 60, 0, 0)) for n in range(4)]
        path, target = self.folder / "move.webp", self.folder / "move.mp4"
        frames[0].save(path, save_all=True, append_images=frames[1:], duration=[100, 300, 100, 500], lossless=True)
        gifs.as_video(str(path), target, Runner())
        made = media.probe(str(target))
        self.assertEqual((made.width, made.height), (100, 60))
        self.assertAlmostEqual(made.duration, 1.0, delta=0.05)

    def test_what_the_window_sends_is_checked(self):
        png = io.BytesIO()
        Image.new("RGBA", (50, 20), (0, 0, 0, 0)).save(png, "PNG")
        bar = "data:image/png;base64," + base64.b64encode(png.getvalue()).decode()
        good = {"parts": [{"start": 1, "end": 99, "speed": 2, "times": 2, "way": "bounce"}], "limit": 10, "bar": bar}
        recipe = gifs.read_recipe(good, 4.0)
        self.assertEqual((recipe.parts[0].end, recipe.bar.getpixel((5, 5)), recipe.bar.mode), (4.0, (255, 255, 255), "RGB"))
        for change in ({"parts": []}, {"parts": [{"start": 3, "end": 1}]}, {"parts": [{"start": 0, "end": 4, "speed": 0.1, "times": 5}]},
                       {"bar": "data:image/png;base64,AAAA"}):  # fmt: skip
            with self.subTest(change), self.assertRaises(MediaError):
                gifs.read_recipe(good | change, 4.0)
        for change in ({"opening": "x"}, {"size": 5000}, {"fps": 0}, {"limit": 500}, {"parts": [{"start": 0, "end": 1, "speed": 0}]}):
            with self.subTest(change), self.assertRaises(ValueError):
                gifs.read_recipe(good | change, 4.0)


if __name__ == "__main__":
    unittest.main()
