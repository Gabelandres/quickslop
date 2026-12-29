"""Links to X, Reddit and pictures. Nothing here goes online: the sites' answers are made up."""
from __future__ import annotations

import http.server
import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import app  # noqa: E402
import links  # noqa: E402
import media  # noqa: E402
import posts  # noqa: E402

PHOTO = {"type": "photo", "id_str": "1", "media_url_https": "https://pbs.twimg.com/media/AAA.jpg", "original_info": {"width": 1536, "height": 1920}}
CLIP = {"type": "video", "id_str": "2", "media_url_https": "https://pbs.twimg.com/thumb/BBB.jpg"}
MOVING = {"type": "animated_gif", "id_str": "3", "media_url_https": "https://pbs.twimg.com/thumb/CCC.jpg"}


class Tool:
    """Stands in for yt-dlp."""

    def __init__(self, **reader) -> None:
        self.reader, self.asked = mock.Mock(**reader), []

    def get_info_extractor(self, name):
        return self.reader

    def extract_info(self, url, download):
        self.asked.append(url)
        found = [{"id": i, "duration": 5, "formats": [{}]} for i in ("2", "3")]
        return {"_type": "playlist", "entries": found}


class Recognising(unittest.TestCase):
    def test_sites(self) -> None:
        for url, site in {
            "https://youtu.be/abc": "youtube", "https://music.youtube.com/watch?v=1": "youtube", "https://x.com/a/status/1": "x",
            "https://mobile.twitter.com/a/status/1": "x", "https://fxtwitter.com/a/status/1": "x", "https://old.reddit.com/r/a/": "reddit",
            "https://v.redd.it/abc": "reddit", "https://netflix.com/": "", "https://notreddit.com/": "", "https://x.com.evil.example/": "",
        }.items():  # fmt: skip
            self.assertEqual(links.site_of(url), site, url)

    def test_straight_links_to_pictures(self) -> None:
        for url in ("https://i.redd.it/a.jpg", "https://pbs.twimg.com/media/A?format=jpg&name=small", "https://example.com/a/B.PNG?x=1"):
            self.assertTrue(links.is_picture(url), url)
        self.assertFalse(links.is_picture("https://example.com/watch?file=a.png"))


class X(unittest.TestCase):
    def read(self, media_list, url="https://x.com/someone/status/12", **more):
        status = {"user": {"name": "Some &amp; one"}, "full_text": "Look &amp; see https://t.co/abc", "extended_entities": {"media": media_list}, **more}
        self.tool = Tool(_extract_status=lambda number: status)
        return posts.read_x(url, self.tool)

    def test_a_mixed_post_keeps_its_order(self) -> None:
        post = self.read([PHOTO, CLIP, MOVING])
        self.assertEqual([item["kind"] for item in post["items"]], ["picture", "video", "gif"])
        self.assertEqual(post["items"][0]["url"], "https://pbs.twimg.com/media/AAA?format=jpg&name=orig")
        self.assertEqual(post["title"], "Some &amp; one - Look & see")

    def test_photos_alone_are_not_looked_up_as_videos(self) -> None:
        self.assertEqual(len(self.read([PHOTO, PHOTO])["items"]), 2)
        self.assertEqual(self.tool.asked, [])

    def test_a_link_to_one_video_picks_it(self) -> None:
        self.assertEqual(self.read([PHOTO, CLIP, MOVING], "https://x.com/a/status/12/video/2")["pick"], 1)
        self.assertIsNone(self.read([PHOTO, CLIP], "https://x.com/a/status/12/photo/1")["pick"])  # Means the whole post.
        self.assertIsNone(self.read([CLIP, MOVING], "https://x.com/a/status/12/video/9")["pick"])

    def test_a_quoted_posts_media_counts(self) -> None:
        quoted = {"extended_entities": {"media": [PHOTO]}}
        self.assertEqual(len(self.read([], quoted_status=quoted)["items"]), 1)

    def test_a_hidden_post_says_so(self) -> None:
        with self.assertRaises(posts.Refused) as caught:
            posts.read_x("https://x.com/a/status/12", Tool(_extract_status=lambda number: {}))
        self.assertEqual(caught.exception.why, "gone")


class Reddit(unittest.TestCase):
    GALLERY = {
        "title": "Two &amp; one", "url": "https://www.reddit.com/gallery/abc",
        "gallery_data": {"items": [{"media_id": "bbb"}, {"media_id": "aaa"}, {"media_id": "bad"}]},
        "media_metadata": {
            "aaa": {"status": "valid", "e": "Image", "m": "image/jpg", "s": {"x": 100, "y": 50, "u": "https://preview.redd.it/aaa.jpg?a=1&amp;s=2"},
                "p": [{"u": "https://preview.redd.it/aaa.jpg?width=108&amp;s=3"}]},
            "bbb": {"status": "valid", "e": "AnimatedImage", "m": "image/gif", "s": {"x": 10, "y": 10, "gif": "https://i.redd.it/bbb.gif"}},
            "bad": {"status": "failed"},
        },
    }  # fmt: skip

    def read(self, post, url="https://www.reddit.com/r/aww/comments/abc/title/?share=1", signed_in=True):
        self.reader = mock.Mock(_is_logged_in=signed_in)
        self.reader._download_json.return_value = [{"data": {"children": [{"data": post}]}}] if isinstance(post, dict) and "title" in post else post
        self.tool = Tool()
        self.tool.reader = self.reader
        return posts.read_reddit(url, self.tool)

    def test_a_gallery_in_the_order_it_was_posted(self) -> None:
        post = self.read(self.GALLERY)
        self.assertEqual([(i["kind"], i["url"]) for i in post["items"]], [("gif", "https://i.redd.it/bbb.gif"), ("picture", "https://i.redd.it/aaa.jpg")])
        self.assertEqual(post["items"][1]["thumb"], "https://preview.redd.it/aaa.jpg?width=108&s=3")
        self.assertEqual(post["title"], "Two & one")

    def test_one_picture_and_a_crosspost(self) -> None:
        one = {"title": "One", "url_overridden_by_dest": "https://i.redd.it/ccc.png"}
        self.assertEqual(self.read(one)["items"][0]["name"], "ccc.png")
        self.assertEqual(self.read({"title": "Again", "url": "/r/x/comments/1", "crosspost_parent_list": [one]})["items"][0]["name"], "ccc.png")

    def test_a_video_is_left_to_yt_dlp(self) -> None:
        post = self.read({"title": "Clip", "url": "https://v.redd.it/ddd"})
        self.assertEqual(([i["kind"] for i in post["items"]], self.tool.asked), (["video", "video"], ["https://www.reddit.com/r/aww/comments/abc/"]))

    def test_every_kind_of_address(self) -> None:
        for url, asked in {
            "https://redd.it/abc": "/comments/abc", "https://www.reddit.com/gallery/abc": "/comments/abc",
            "https://old.reddit.com/user/me/comments/abc/x": "/user/me/comments/abc", "https://rxddit.com/r/aww/comments/abc": "/r/aww/comments/abc",
        }.items():  # fmt: skip
            self.read(self.GALLERY, url)
            self.assertEqual(self.reader._download_json.call_args.args[0], f"https://www.reddit.com{asked}/.json", url)

    def test_share_links_are_followed(self) -> None:
        reader = mock.Mock(_is_logged_in=True)
        reader._request_webpage.return_value.url = "https://www.reddit.com/r/aww/comments/abc/title/?share_id=1"
        reader._download_json.return_value = [{"data": {"children": [{"data": self.GALLERY}]}}]
        tool = Tool()
        tool.reader = reader
        self.assertEqual(len(posts.read_reddit("https://www.reddit.com/r/aww/s/AbC", tool)["items"]), 2)

    def test_signed_out_and_private(self) -> None:
        for post, signed_in, why in ((self.GALLERY, False, "sign-in"), ({"reason": "private"}, True, "sign-in"), ({"reason": "banned"}, True, "gone")):
            with self.assertRaises(posts.Refused) as caught:
                self.read(post, signed_in=signed_in)
            self.assertEqual(caught.exception.why, why)
        self.reader._request_webpage.assert_not_called()


class Messages(unittest.TestCase):
    def ask(self, answer: dict, cookies=None, site="reddit") -> links.LinkError:
        runner = mock.Mock()
        runner.start.return_value.communicate.return_value = (json.dumps(answer), "")
        with self.assertRaises(links.LinkError) as caught:
            links.read_post("https://example.com", site, cookies, runner)
        return caught.exception

    def test_each_refusal(self) -> None:
        wants = self.ask({"error": "", "why": "sign-in"})
        self.assertEqual((wants.kind, "Reddit wants you to be signed in" in str(wants)), (links.SIGN_IN, True))
        self.assertIn("deleted or age-restricted", str(self.ask({"error": "", "why": "gone"}, site="x")))
        self.assertEqual(self.ask({"error": "", "why": "gone"}, {"file": "x"}).kind, "")
        self.assertIn("no video, GIF or picture", str(self.ask({"error": "", "why": "empty"})))
        nsfw = self.ask({"error": "ERROR: [twitter] 1: NSFW tweet requires authentication. Use --cookies", "why": ""}, site="x")
        self.assertEqual((nsfw.kind, str(nsfw)[:6]), (links.SIGN_IN, "X want"))


class Site(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass


class Fetching(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        holder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(holder.cleanup)
        cls.folder = Path(holder.name)
        make = [media.FFMPEG, "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x240:r=15:d=2"]
        subprocess.run([*make, "-pix_fmt", "yuv420p", cls.folder / "silent.mp4"], check=True)
        subprocess.run([*make, "-frames:v", "1", cls.folder / "still.png"], check=True)
        (cls.folder / "page.html").write_text("<p>not a picture</p>")
        site = http.server.ThreadingHTTPServer(("127.0.0.1", 0), lambda *a: Site(*a, directory=str(cls.folder)))
        cls.addClassCleanup(site.server_close)
        cls.addClassCleanup(site.shutdown)
        threading.Thread(target=site.serve_forever, daemon=True).start()
        cls.at = f"http://127.0.0.1:{site.server_address[1]}"

    def setUp(self) -> None:
        change = mock.patch.object(app, "CACHE", self.folder / f"cache {self.id()}")
        change.start()
        self.addCleanup(change.stop)
        app.CACHE.mkdir(exist_ok=True)
        self.app = app.App()

    def finish(self) -> None:
        end = time.monotonic() + 30
        while self.app.job and time.monotonic() < end:
            time.sleep(0.02)

    def item(self, kind: str) -> dict:
        if kind == "picture":
            return {"kind": kind, "url": f"{self.at}/still.png", "thumb": f"{self.at}/still.png"}
        info = {"id": "1", "title": "t", "extractor": "generic", "extractor_key": "Generic", "webpage_url": f"{self.at}/silent.mp4", "formats": [
            {"format_id": "a", "url": f"{self.at}/silent.mp4", "ext": "mp4", "vcodec": "h264", "acodec": "none", "width": 320, "height": 240, "protocol": "http"}]}  # fmt: skip
        return {"kind": kind, "thumb": "", "duration": None, "info": info}

    def give(self, *kinds: str, pick=None):
        post = {"title": "A post", "items": [self.item(kind) for kind in kinds], "pick": pick}
        change = mock.patch.object(links, "read_post", lambda *a: json.loads(json.dumps(post)))
        change.start()
        self.addCleanup(change.stop)

    def open(self, place: str, url="https://x.com/a/status/1") -> None:
        self.app.open_text(url, place)
        self.finish()

    def test_a_silent_gif_opens_as_a_video(self) -> None:
        self.give("gif")
        self.open("video")
        self.assertIsNone(self.app.error)
        self.assertEqual((self.app.source.title, self.app.source.width, self.app.source.audio_tracks), ("A post", 320, 0))

    def test_pictures_go_to_the_images_tab(self) -> None:
        self.give("picture", "picture")
        self.open("video")
        self.assertEqual([p["name"] for p in self.app.snapshot()["pictures"]], ["A post 1.png", "A post 2.png"])
        self.assertEqual((self.app.shown, self.app.post), (1, None))

    def test_a_mixed_post_waits_for_a_choice(self) -> None:
        self.give("picture", "gif", "picture")
        self.open("video")
        shown = self.app.snapshot()["post"]
        self.assertEqual([i["kind"] for i in shown["items"]], ["picture", "gif", "picture"])
        self.assertNotIn("url", shown["items"][0])
        self.app.choose_from_post(1, "video")
        self.finish()
        self.assertEqual(self.app.source.title, "A post 2")
        self.app.choose_from_post(0, "gif")  # Still there after opening one.
        self.finish()
        self.assertEqual(self.app.still["title"], "A post 1")
        self.app.choose_from_post(None, "video")
        self.finish()
        self.assertEqual(len(self.app.pictures), 2)
        with self.assertRaises(media.MediaError):
            self.app.choose_from_post(7, "video")

    def test_a_picked_video_opens_straight_away(self) -> None:
        self.give("gif", "gif", pick=1)
        self.open("gif")
        self.assertEqual((self.app.source.title, self.app.post), ("A post 2", None))

    def test_a_video_does_not_fit_the_images_tab(self) -> None:
        self.give("video")
        self.open("images")
        self.assertIn("a video, not pictures", self.app.error["message"])
        self.open("images", "https://youtu.be/abc")
        self.assertIn("That's a video", self.app.error["message"])

    def test_links_straight_to_a_picture(self) -> None:
        self.open("images", f"{self.at}/still.png")
        self.assertEqual(self.app.snapshot()["pictures"][0]["name"], "still.png")
        for wrong, words in (("page.html", "doesn't lead to a picture"), ("missing.png", "isn't there any more")):
            self.open("images", f"{self.at}/{wrong}")
            self.assertIn(words, self.app.error["message"])
        self.assertEqual(len(list((app.CACHE / "pictures").iterdir())), 1)  # Nothing half-finished is left.


if __name__ == "__main__":
    unittest.main()
