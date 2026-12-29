"""Run with:  python -m unittest discover tests

Encodes a few short generated clips for real, so it needs ffmpeg.
"""
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import app  # noqa: E402
import gifs  # noqa: E402
import links  # noqa: E402
import media  # noqa: E402
from media import Settings, Source  # noqa: E402


def fake(duration=600.0, width=1920, height=1080, fps=60.0, **more) -> Source:
    base = dict(path="x.mp4", title="x", size=10**9, vcodec="h264", pix_fmt="yuv420p", hdr=False,
                audio_tracks=1, container="mov,mp4")  # fmt: skip
    return Source(duration=duration, width=width, height=height, fps=fps, **{**base, **more})


class Planning(unittest.TestCase):
    def test_quality_only_falls_as_the_clip_gets_longer(self):
        source, order = fake(), ["sharp", "good", "fair", "rough", "bad"]
        tiers = [order.index(media.plan(source, 0, s, Settings())["tier"]) for s in range(5, 600, 5)]
        self.assertEqual(tiers, sorted(tiers))
        self.assertEqual(tiers[0], 0)
        self.assertEqual(tiers[-1], 4)

    def test_estimate_never_passes_the_limit(self):
        for limit in (10, 20):
            for seconds in (1, 7, 30, 61, 200, 340):
                chosen = media.plan(fake(), 0, seconds, Settings(limit_mb=limit))
                self.assertLess(chosen["estimate"], limit * media.MB, (limit, seconds))

    def test_longest_is_the_real_boundary(self):
        for settings in (Settings(), Settings(limit_mb=10), Settings(sound="mute"), Settings(height=720),
                         Settings(fps="full"), Settings(height=360, fps="half")):  # fmt: skip
            for source in (fake(9000), fake(9000, busy=1.6), fake(9000, busy=0.4), fake(9000, audio_tracks=0)):
                longest = media.plan(source, 0, 9000, settings)["longest"]
                self.assertTrue(media.plan(source, 0, longest - 0.5, settings)["fits"], settings)
                self.assertFalse(media.plan(source, 0, longest + 5, settings)["fits"], settings)

    def test_ladder_matches_what_is_chosen(self):
        for source in (fake(), fake(fps=30.0), fake(width=1280, height=720), fake(width=2560, height=1440)):
            for settings in (Settings(), Settings(sound="mute"), Settings(height=720), Settings(fps="half")):
                ladder = media.plan(source, 0, 10, settings)["ladder"]
                self.assertEqual([s["until"] for s in ladder], sorted(s["until"] for s in ladder))
                for step in ladder:
                    chosen = media.plan(source, 0, step["until"] - 0.2, settings)
                    self.assertEqual((chosen["label"], chosen["tier"]), (step["label"], step["tier"]))

    def test_busy_footage_has_to_be_shorter(self):
        longest = [media.plan(fake(busy=b), 0, 60, Settings())["longest"] for b in (0.5, 1, 1.5)]
        self.assertEqual(longest, sorted(longest, reverse=True))

    def test_picking_a_resolution_overrides_too_long(self):
        source = fake(1200)
        self.assertFalse(media.plan(source, 0, 1200, Settings())["fits"])
        chosen = media.plan(source, 0, 1200, Settings(height=480))
        self.assertEqual((chosen["fits"], chosen["tier"], chosen["short"]), (True, "bad", 480))

    def test_cropping_leaves_more_bits_for_what_is_kept(self):
        whole = media.plan(fake(), 0, 90, Settings())
        part = media.plan(fake(), 0, 90, Settings(crop=(0.25, 0.25, 0.5, 0.5)))
        self.assertNotEqual(whole["tier"], "sharp")
        self.assertEqual((part["width"], part["height"], part["tier"]), (960, 540, "sharp"))
        square = media.plan(fake(), 0, 5, Settings(crop=(0.21875, 0, 0.5625, 1)))
        self.assertEqual((square["width"], square["height"]), (1080, 1080))

    def test_exact_sizes_are_used_as_they_are(self):
        for size in ((1000, 300), (3840, 2160), (64, 64)):
            chosen = media.plan(fake(1200), 0, 1200, Settings(size=size))
            self.assertEqual((chosen["width"], chosen["height"], chosen["fits"]), (*size, True))
            longest = media.plan(fake(90000), 0, 90000, Settings(size=size))["longest"]
            self.assertFalse(media.plan(fake(90000), 0, longest + 5, Settings(size=size))["fits"])

    def test_a_larger_limit_allows_longer_clips(self):
        longest = [media.plan(fake(9000), 0, 60, Settings(limit_mb=mb))["longest"] for mb in (8, 20, 50, 500)]
        self.assertEqual(longest, sorted(longest))
        self.assertGreater(longest[2], longest[1] * 2.4)
        self.assertLess(media.plan(fake(9000), 0, 10, Settings(limit_mb=500))["estimate"], 60 * media.MB)

    def test_changed_pictures_are_never_plain_copies(self):
        small = fake(5, size=10**6)
        self.assertTrue(media.plan(small, 0, 5, Settings())["copy"])
        for settings in (Settings(crop=(0, 0, 0.5, 1)), Settings(size=(1280, 720)), Settings(limit_mb=0.5)):
            self.assertFalse(media.plan(small, 0, 5, settings)["copy"])

    def test_settings_from_the_window_are_checked(self):
        good = app.read_settings({"limit": 37.5, "size": [1281, 720], "crop": [0, 0.1, 1, 0.9]})
        self.assertEqual((good.limit_mb, good.size, good.crop), (37.5, (1280, 720), (0, 0.1, 1, 0.9)))
        self.assertEqual(app.read_settings({}).limit_mb, 20)
        for bad in ({"limit": 0}, {"limit": 9999}, {"size": [8, 720]}, {"size": [5000, 720]}, {"size": [720]},
                    {"crop": [0.5, 0, 0.6, 1]}, {"crop": [-0.1, 0, 0.5, 1]}, {"crop": [0, 0, 0, 1]}):  # fmt: skip
            with self.assertRaises(ValueError, msg=bad):
                app.read_settings(bad)

    def test_never_upscales_and_keeps_shape(self):
        for width, height in ((640, 360), (1080, 1920), (3440, 1440), (854, 480), (202, 360)):
            for side in media.HEIGHTS:
                w, h = media.frame_size(fake(width=width, height=height), side)
                self.assertLessEqual((w, h), (width + 1, height + 1))
                self.assertEqual((w % 2, h % 2), (0, 0))
                self.assertAlmostEqual(w / h, width / height, delta=0.02 * width / height)

    def test_high_frame_rates_come_down_to_sixty(self):
        self.assertLessEqual(media.full_and_half_fps(144)[0], 60)
        self.assertEqual(media.full_and_half_fps(120), (60, 30))
        self.assertEqual(media.full_and_half_fps(30), (30, 30))
        self.assertEqual(media.full_and_half_fps(59.94), (59.94, 29.97))


class Text(unittest.TestCase):
    def test_link_start_times(self):
        for url, want in (("https://youtu.be/x?t=95", 95), ("https://youtu.be/x?t=1h2m3s", 3723),
                          ("https://youtu.be/x", 0), ("https://youtu.be/x?t=junk", 0)):  # fmt: skip
            self.assertEqual(links.start_time(url), want)

    def test_only_web_links_count_as_links(self):
        self.assertTrue(links.is_link("https://www.youtube.com/watch?v=abc"))
        for text in ("--exec calc", "file:///c:/x.mp4", "C:\\clips\\a.mp4", "https://a b"):
            self.assertFalse(links.is_link(text))

    def test_file_names_are_safe(self):
        self.assertEqual(app.safe_name('Ace? "1v5" <clutch> a/b\\c:'), "Ace 1v5 clutch a b c")
        self.assertEqual(app.safe_name("..."), "clip")
        self.assertEqual(app.safe_name("CON"), "CON clip")


class Mislabelled(unittest.TestCase):
    """Videos whose colour label means nothing, as some on X have. ffmpeg refuses them as they are, though newer ones only refuse AV1."""

    def test_every_way_of_reading_one(self):
        kinds = {"h264": ("libx264", "h264_metadata"), "hevc": ("libx265", "hevc_metadata"), "av1": ("libsvtav1", "av1_metadata")}
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder, ThreadPoolExecutor() as pool:
            list(pool.map(lambda item: self.check(Path(folder), item[0], *item[1]), kinds.items()))

    def check(self, folder, kind, encoder, label):
        plain, wrong = folder / f"{kind} plain.mp4", folder / f"{kind}.mp4"
        make = [media.FFMPEG, "-v", "error"]
        subprocess.run([*make, "-f", "lavfi", "-i", "testsrc2=s=320x240:r=15:d=2", "-f", "lavfi", "-i", "sine=d=2", "-pix_fmt", "yuv420p",
                        "-c:v", encoder, plain], check=True, capture_output=True)  # fmt: skip
        subprocess.run([*make, "-i", plain, "-c", "copy", "-bsf:v", f"{label}=matrix_coefficients=3", wrong], check=True)
        source, runner, quiet = media.probe(str(wrong)), media.Runner(), lambda *a: None
        self.assertEqual((source.vcodec, media.probe(str(plain)).mend), (kind, ""))
        self.assertGreater(len(media.thumbnail(source, 1)), 500)
        media.measure(source)
        settings = Settings(limit_mb=1, height=120)
        clip, preview, gif = folder / f"{kind} clip.mp4", folder / f"{kind} preview.mp4", folder / f"{kind}.gif"
        media.export(source, media.plan(source, 0, 1.5, settings), settings, clip, runner, quiet)
        media.make_preview(source, preview, runner, quiet)
        gifs.make(str(wrong), source, gifs.Recipe(parts=(gifs.Part(0, 1, 1),), size=160), gif, runner, quiet)
        for made in (clip, preview, gif):
            self.assertGreater(media.probe(str(made)).duration, 0.9, made.name)


class Encoding(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.folder = Path(cls.temp.name)
        noise = "testsrc2=s=1280x720:r=60:d=6,noise=alls=40:allf=t"  # Noise is the worst case.
        makes = {
            "noisy.mp4": ["-f", "lavfi", "-i", noise, "-f", "lavfi", "-i", "sine=440:d=6", "-c:a", "aac",
                          "-f", "lavfi", "-i", "sine=880:d=6", "-map", "0", "-map", "1", "-map", "2",
                          "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"],
            "tall it's & silent.mp4": ["-f", "lavfi", "-i", "testsrc2=s=360x640:r=30:d=3",
                                       "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"],
            "hdr.mkv": ["-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=2", "-c:v", "libx265", "-pix_fmt",
                        "yuv420p10le", "-x265-params",
                        "log-level=error:colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc"],
        }  # fmt: skip

        def make(item):
            # Inputs must all come before the codec options.
            name, args = item
            inputs, rest, i = [], [], 0
            while i < len(args):
                if args[i] == "-f" and args[i + 2] == "-i":
                    inputs += args[i : i + 4]
                    i += 4
                else:
                    rest.append(args[i])
                    i += 1
            subprocess.run([media.FFMPEG, "-v", "error", "-y", *inputs, *rest, str(cls.folder / name)], check=True)

        with ThreadPoolExecutor(3) as pool:
            list(pool.map(make, makes.items()))

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def encode(self, name, start, end, settings):
        source = media.probe(str(self.folder / name))
        chosen = media.plan(source, start, end, settings)
        target = self.folder / f"out-{self.id().rsplit('.')[-1]}.mp4"
        seen = []
        media.export(source, chosen, settings, target, media.Runner(), lambda f, label: seen.append((label, f)))
        # Progress only steps back when a second, tighter attempt starts.
        first = [f for label, f in seen if "tightening" not in label]
        self.assertEqual(first, sorted(first))
        self.assertLess(target.stat().st_size, settings.limit_mb * media.MB)
        return source, chosen, media.probe(str(target))

    def test_worst_case_noise_stays_under_the_limit(self):
        _, chosen, made = self.encode("noisy.mp4", 0.5, 5.5, Settings(limit_mb=1))
        self.assertAlmostEqual(made.duration, 5.0, delta=0.1)
        self.assertEqual((made.width, made.height), (chosen["width"], chosen["height"]))
        self.assertGreater(made.size, 0.8 * media.MB)  # And it uses the room it has.

    def test_cropping_keeps_the_right_part_at_the_right_size(self):
        red = self.folder / "corner.mp4"  # Red in the bottom right quarter only.
        paint = "color=blue:s=640x360:r=30:d=1,drawbox=x=320:y=180:w=320:h=180:c=red:t=fill"
        subprocess.run([media.FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", paint, "-pix_fmt", "yuv420p", str(red)], check=True)
        *_, made = self.encode("corner.mp4", 0, 1, Settings(crop=(0.5, 0.5, 0.5, 0.5), size=(400, 300)))
        self.assertEqual((made.width, made.height), (400, 300))
        frame = subprocess.run([media.FFMPEG, "-v", "error", "-i", made.path, "-frames:v", "1", "-vf", "scale=8:8",
                                "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"], capture_output=True, check=True).stdout  # fmt: skip
        self.assertGreater(min(frame[0::3]), 200)
        self.assertLess(max(frame[2::3]), 60)

    def test_mixing_both_sound_tracks(self):
        *_, made = self.encode("noisy.mp4", 1, 3, Settings(limit_mb=2, sound="mix"))
        self.assertEqual(made.audio_tracks, 1)

    def test_tall_silent_video_with_an_awkward_name(self):
        *_, made = self.encode("tall it's & silent.mp4", 1, 2.5, Settings())
        self.assertEqual((made.width, made.height, made.audio_tracks), (360, 640, 0))

    def test_small_file_is_copied_untouched(self):
        source, chosen, made = self.encode("tall it's & silent.mp4", 0, 3, Settings())
        self.assertTrue(chosen["copy"])
        self.assertEqual(source.size, made.size)

    def test_busier_footage_measures_higher(self):
        noisy, calm = (media.measure(media.probe(str(self.folder / n))) for n in ("noisy.mp4", "hdr.mkv"))
        self.assertGreater(noisy, calm)

    def test_hdr_becomes_ordinary_colour(self):
        source, _, made = self.encode("hdr.mkv", 0, 2, Settings())
        self.assertTrue(source.hdr)
        self.assertEqual((made.hdr, made.pix_fmt, made.vcodec), (False, "yuv420p", "h264"))


if __name__ == "__main__":
    unittest.main()
