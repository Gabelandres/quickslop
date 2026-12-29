"""AI enlarging. The real thing only runs where there's a graphics card for it."""
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import images  # noqa: E402
import numpy as np  # noqa: E402
import upscale  # noqa: E402
from images import Enhance  # noqa: E402
from media import Cancelled, MediaError  # noqa: E402
from PIL import Image  # noqa: E402
from test_images import scene  # noqa: E402


def works() -> bool:
    if not upscale.ready():
        return False
    try:
        upscale.enlarge(scene(64, 48), 2, "drawing")
        return True
    except MediaError:
        return False


HAS_GPU = works()


def apart(a, b) -> float:
    return float(np.abs(np.asarray(a.convert("RGB"), float) - np.asarray(b.convert("RGB"), float)).mean())


@unittest.skipUnless(HAS_GPU, "no upscaler, or no graphics card for it")
class Enlarging(unittest.TestCase):
    def test_every_size_and_method_comes_out_right(self):
        for size in ((1, 1), (300, 5), (260, 26), (333, 211)):
            for times, kind in ((2, "photo"), (4, "drawing")):
                with self.subTest(size=size, times=times, kind=kind):
                    image = scene(*size)
                    big = upscale.enlarge(image, times, kind)
                    self.assertEqual((big.size, big.mode), ((size[0] * times, size[1] * times), "RGB"))
                    self.assertLess(apart(big.resize(size, Image.Resampling.BOX), image), 6)

    def test_big_pictures_have_no_seams(self):
        image = scene(700, 260)
        with mock.patch.object(upscale, "BLOCK", 256):
            pieces = upscale.enlarge(image, 2, "drawing")
        self.assertLess(apart(pieces, upscale.enlarge(image, 2, "drawing")), 1.0)

    def test_edges_get_sharper_than_stretching(self):
        blocks = np.random.default_rng(3).integers(30, 225, (12, 16), "uint8")
        crisp = Image.fromarray(blocks).resize((640, 480), Image.Resampling.NEAREST).convert("RGB")
        small = crisp.resize((160, 120), Image.Resampling.LANCZOS)
        plain = small.resize(crisp.size, Image.Resampling.LANCZOS)
        self.assertLess(apart(upscale.enlarge(small, 4, "photo"), crisp), apart(plain, crisp))

    def test_see_through_areas_stay_clear_without_a_dark_rim(self):
        values = np.zeros((120, 160, 4), "uint8")
        values[30:90, 40:120] = (240, 200, 60, 255)  # Black hides under the see-through part.
        big = np.asarray(images.enhance(Image.fromarray(values), Enhance(enlarge=4, method="photo")))
        self.assertEqual((big.shape, big[10, 10, 3], big[240, 320, 3]), ((480, 640, 4), 0, 255))
        rim = big[(big[..., 3] > 60)]
        self.assertGreater(int(rim[:, 0].min()), 190)

    def test_converting_reports_progress_and_can_be_cancelled(self):
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "in.png")
            scene(900, 700).save(path)
            seen, picture = [], images.look(path, "in.png")
            wish = Enhance(enlarge=2, method="photo")
            data, done = images.convert(picture, "jpg", 0, 10, wish, on_progress=seen.append)
            self.assertEqual((done["width"], done["height"], seen[-1]), (1800, 1400, 1.0))
            self.assertEqual(seen, sorted(seen))
            self.assertGreater(len(set(seen)), 4)
            start = time.monotonic()

            def stop():
                if time.monotonic() - start > 0.7:
                    raise Cancelled()

            with self.assertRaises(Cancelled):
                images.convert(picture, "jpg", 0, 10, Enhance(enlarge=4, method="photo"), stop)
            self.assertLess(time.monotonic() - start, 2.5)

    def test_close_up_matches_the_same_part_of_the_whole(self):
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "in.png")
            scene(400, 300).save(path)
            wish = Enhance(colour=True, enlarge=2, method="drawing")
            import io

            part = Image.open(io.BytesIO(images.closeup(path, wish, (0.25, 0.5, 0.75, 1.0))))
            whole = images.enhance(scene(400, 300), wish)
            self.assertEqual(part.size, (400, 300))
            self.assertLess(apart(part, whole.crop((200, 300, 600, 600))), 3)


class Trouble(unittest.TestCase):
    def test_a_missing_upscaler_is_explained(self):
        with mock.patch.object(upscale, "EXE", None), self.assertRaisesRegex(MediaError, "missing"):
            upscale.enlarge(scene(), 2, "photo")

    def test_a_scrambled_result_is_never_kept(self):
        def scramble(work, model, count, stop, on_progress):
            for source in (work / "in").iterdir():
                with Image.open(source) as image:
                    Image.new("RGB", (image.width * 4, image.height * 4)).save(work / "out" / source.name)

        with mock.patch.object(upscale, "EXE", Path("x")), mock.patch.object(upscale, "_run", scramble):
            with self.assertRaisesRegex(MediaError, "graphics card"):
                upscale.enlarge(scene(), 2, "photo")

    def test_a_program_that_fails_is_explained(self):
        with mock.patch.object(upscale, "EXE", Path(sys.executable)), self.assertRaisesRegex(MediaError, "graphics card"):
            upscale.enlarge(scene(), 2, "photo")


if __name__ == "__main__":
    unittest.main()
