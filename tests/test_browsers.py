"""Choosing a browser to sign in to YouTube with. Uses throwaway profiles and made-up cookies only."""
from __future__ import annotations

import http.cookiejar
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import app  # noqa: E402
import browsers  # noqa: E402
import links  # noqa: E402
from media import MediaError  # noqa: E402

LATER = int(time.time()) + 900_000


def cookie(name: str, domain: str, **more) -> dict:
    return {"name": name, "value": "made-up", "domain": domain, "path": "/", "secure": True, "expires": LATER, **more}


class Temporary(unittest.TestCase):
    def setUp(self) -> None:
        holder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(holder.cleanup)
        self.folder = Path(holder.name)
        self.patch(browsers, "PROFILES", self.folder / "sign-in")

    def patch(self, where, name: str, value) -> None:
        change = mock.patch.object(where, name, value)
        change.start()
        self.addCleanup(change.stop)


class Finding(Temporary):
    def test_lists_known_browsers_that_are_really_there(self) -> None:
        for name in ("msedge.exe", "opera.exe", "launcher.exe", "iexplore.exe", "firefox.exe"):
            (self.folder / name).touch()
        commands = [
            str(self.folder / "firefox.exe"),
            f'"{self.folder / "Launcher.exe"}"',
            f'"{self.folder / "msedge.exe"}" --some-option',
            str(self.folder / "iexplore.exe"),
            f'"{self.folder / "chrome.exe"}"',  # Listed by Windows, but uninstalled.
        ]
        self.patch(browsers, "_registered", lambda: commands)
        found = browsers.installed()
        self.assertEqual(list(found), ["edge", "firefox", "opera"])
        self.assertTrue(found["opera"]["program"].endswith("opera.exe"))

    def test_a_browser_that_was_removed_gives_a_clear_message(self) -> None:
        self.patch(browsers, "_registered", lambda: [])
        with self.assertRaisesRegex(MediaError, "isn't on this PC"):
            browsers.save_cookies("chrome", self.folder / "cookies.txt")


class Cookies(Temporary):
    ALL = [
        cookie("SAPISID", ".youtube.com"),
        cookie("HIDDEN", "www.youtube.com", httpOnly=True),
        cookie("SESSION", ".youtube.com", expires=-1),
        cookie("GOOGLE", ".google.com"),
        cookie("FAKE", ".notyoutube.com"),
    ]

    def test_only_youtube_cookies_are_handed_over(self) -> None:
        self.patch(browsers, "_ask", lambda key, method: {"cookies": self.ALL})
        target = self.folder / "cookies.txt"
        browsers.save_cookies("edge", target)
        jar = http.cookiejar.MozillaCookieJar(target)
        jar.load(ignore_discard=True, ignore_expires=True)
        self.assertEqual({c.name for c in jar}, {"SAPISID", "HIDDEN", "SESSION"})

    def test_the_cookie_file_is_gone_after_use(self) -> None:
        self.patch(browsers, "_ask", lambda key, method: {"cookies": self.ALL})
        with links._command({"window": "edge"}) as command:
            jar = Path(command[command.index("--cookies") + 1])
            self.assertIn("SAPISID", jar.read_text(encoding="utf-8"))
        self.assertFalse(jar.exists())

    def test_trouble_with_the_browser_points_to_the_sign_in_list(self) -> None:
        self.patch(browsers, "_registered", lambda: [])
        with self.assertRaises(links.LinkError) as caught, links._command({"window": "edge"}):
            pass
        self.assertEqual(caught.exception.kind, links.SIGN_IN)

    def test_a_real_browser_keeps_and_returns_them(self) -> None:
        key = next((key for key in browsers.installed() if key != "firefox"), None)
        if not key:
            self.skipTest("needs Edge, Chrome or a similar browser")
        (browsers.PROFILES / key).mkdir(parents=True)
        browsers._ask(key, "Storage.setCookies", {"cookies": [cookie("SAPISID", ".youtube.com"), cookie("GOOGLE", ".google.com")]})
        self.assertEqual([(c["name"], c["value"]) for c in browsers._cookies(key)], [("SAPISID", "made-up")])


class Choosing(Temporary):
    def setUp(self) -> None:
        super().setUp()
        self.patch(app, "SETTINGS", self.folder / "settings.json")
        self.app = app.App()
        self.app.browsers = [{"id": "edge", "name": "Microsoft Edge"}, {"id": "firefox", "name": "Firefox"}]

    def test_firefox_needs_no_window(self) -> None:
        self.app.sign_in("firefox", "")
        self.assertEqual(json.loads(app.SETTINGS.read_text())["sign_in"], {"browser": "firefox"})
        self.assertEqual(self.app._show_sign_in(), "firefox")

    def test_a_browser_already_signed_in_is_used_straight_away(self) -> None:
        (browsers.PROFILES / "edge").mkdir(parents=True)
        (browsers.PROFILES / "edge" / "signed-in").touch()
        self.app.sign_in("edge", "")
        self.assertEqual(self.app._show_sign_in(), "edge")

    def test_a_failed_sign_in_changes_nothing(self) -> None:
        def nobody(key, runner):
            raise MediaError("nobody signed in")

        self.patch(browsers, "sign_in", nobody)
        self.app.sign_in("edge", "")
        end = time.monotonic() + 5
        while self.app.job and time.monotonic() < end:
            time.sleep(0.01)
        self.assertEqual(self.app.error["message"], "nobody signed in")
        self.assertEqual(self.app._show_sign_in(), "")

    def test_unknown_browsers_are_refused(self) -> None:
        with self.assertRaises(MediaError):
            self.app.sign_in("..", "")

    def keep(self, *keys: str) -> None:
        for key in keys:
            (browsers.PROFILES / key / "Default").mkdir(parents=True)
            (browsers.PROFILES / key / "signed-in").touch()

    def saved(self) -> list[str]:
        return [browser["id"] for browser in self.app.snapshot()["savedSignIns"]]

    def test_deleting_the_sign_in_being_used_also_stops_using_it(self) -> None:
        self.keep("edge", "chrome")
        self.app.set_sign_in({"window": "edge"})
        self.app.delete_sign_in("edge")
        self.assertEqual((self.saved(), self.app._show_sign_in()), (["chrome"], ""))

    def test_deleting_another_one_leaves_the_choice_alone(self) -> None:
        self.keep("edge", "chrome")  # Chrome isn't in this app's list of browsers, as if it was uninstalled.
        self.app.set_sign_in({"window": "edge"})
        self.app.delete_sign_in("chrome")
        self.assertEqual((self.saved(), self.app._show_sign_in()), (["edge"], "edge"))

    def test_only_its_own_profiles_can_be_deleted(self) -> None:
        self.keep("edge")
        for odd in ("..", "", ".", "edge/Default", str(self.folder)):
            with self.assertRaises(MediaError):
                self.app.delete_sign_in(odd)
        self.assertEqual(self.saved(), ["edge"])

    def test_says_so_when_something_could_not_be_deleted(self) -> None:
        self.keep("edge")
        self.app.set_sign_in({"window": "edge"})
        self.patch(browsers.time, "sleep", lambda seconds: None)
        with open(browsers.PROFILES / "edge" / "Default" / "Cookies", "w"):  # Windows won't delete an open file.
            with self.assertRaisesRegex(MediaError, "Couldn't delete all"):
                self.app.delete_sign_in("edge")
        self.assertEqual((self.saved(), self.app._show_sign_in(), browsers.signed_in("edge")), (["edge"], "", False))


if __name__ == "__main__":
    unittest.main()
