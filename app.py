"""Quickslop: fit videos under Discord's upload limit, make GIFs, and convert pictures.

Runs a small server that only this computer can reach, and opens it in its own
window. It stops by itself a little after that window is closed.
"""
from __future__ import annotations

import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.request
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import browsers
import desktop
import links
import media
from media import NO_WINDOW, Cancelled, MediaError, Runner, Settings

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
CACHE = Path(os.environ.get("QUICKSLOP_CACHE") or ROOT / "cache")
PORT = int(os.environ.get("QUICKSLOP_PORT") or 47830)
ASK_FOR_SECTION = 20 * 60  # Links longer than this ask which part to download.
MOVING_TYPES = {".gif": "image/gif", ".webp": "image/webp", ".png": "image/png", ".apng": "image/png", ".avif": "image/avif"}
CLOSE_AFTER = 45  # Seconds without a window before the server stops.
VIDEO_TYPES = "*.mp4 *.mkv *.mov *.webm *.avi *.m4v *.ts *.flv *.wmv"


def user_folder(setting: str, value: str, usual: str) -> Path:
    """Where Windows keeps this person's videos or pictures, even if they moved it."""
    if os.environ.get(setting):
        return Path(os.environ[setting])
    try:
        import winreg

        key = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:
            return Path(os.path.expandvars(winreg.QueryValueEx(handle, value)[0])) / "Quickslop"
    except (ImportError, OSError):
        return Path.home() / usual / "Quickslop"


OUTPUT = user_folder("QUICKSLOP_OUTPUT", "My Video", "Videos")
PICTURES = user_folder("QUICKSLOP_PICTURES", "My Pictures", "Pictures")


def safe_name(title: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", title)
    name = re.sub(r"\s+", " ", name).strip(" .")[:80].strip(" .")
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)", name):
        name += " clip"
    return name or "clip"


def free_path(folder: Path, stem: str, ext: str = ".mp4") -> Path:
    path, count = folder / f"{stem}{ext}", 2
    while path.exists():
        path, count = folder / f"{stem} {count}{ext}", count + 1
    return path


def picture_tools():
    """The images module. It needs libraries that the launcher installs, so it loads on first use."""
    try:
        import images
    except ImportError:
        raise MediaError(
            'The picture tools aren\'t installed yet. Close Quickslop and open it with "Start Quickslop.bat".'
        ) from None
    return images


def tidy_cache(keep: str = "") -> None:
    """Delete downloads that are no longer open. Whatever is still playing goes next time."""
    for old in CACHE.iterdir():
        try:
            if old.is_file() and old != Path(keep):
                old.unlink()
        except OSError:
            pass


def tidy_working_files() -> None:
    """Delete what a crash or a forced shutdown in the middle of a job left in the temporary folder."""
    for old in Path(tempfile.gettempdir()).glob("quickslop-*"):
        try:
            if time.time() - old.stat().st_mtime > 24 * 3600:
                shutil.rmtree(old, ignore_errors=True)
        except OSError:
            pass


class App:
    """All state lives here. The window draws whatever snapshot() returns."""

    def __init__(self) -> None:
        self.changed = threading.Condition()
        self.version = 0
        self.source: media.Source | None = None
        self.source_id = ""
        self.measured = False
        self.preview = ""  # Path of the file the window plays.
        self.link: dict | None = None  # A long link, waiting for a section.
        self.post: dict | None = None  # A post with several things in it, waiting for a choice.
        self.shown = 0  # Goes up when the window should turn to the Images tab.
        self.job: dict | None = None
        self.runner: Runner | None = None
        self.error: dict | None = None
        self.results: list[dict] = []
        self.clients = 0
        self.last_seen = time.monotonic() + 90  # Grace for the window to open.
        self.thumb_slots = threading.Semaphore(3)
        self.still: dict | None = None  # A picture opened in the GIF tab, instead of the video.
        self.gifs: list[dict] = []
        self.sketch: Runner | None = None  # The GIF preview being made, if any.
        self.sketching = threading.Lock()
        self.pictures: list[dict] = []  # Each has an id, a picture, and maybe a result or an error.
        self.ai_turn = threading.Lock()
        self.ai_asked = 0
        # Never remembered, so that nobody's account is used without them choosing it that day.
        self.sign_ins: dict[str, dict] = {}  # Site: which sign-in to use for it.
        self.browsers = [{"id": key, "name": browser["name"]} for key, browser in browsers.installed().items()]

    # ---- state

    def _show_sign_ins(self) -> dict[str, str]:
        """Which choice is in use for each site: a browser's id, or file."""
        return {site: c.get("browser") or c.get("window") or "file" for site, c in self.sign_ins.items()}

    def _show_post(self) -> dict | None:
        if not self.post:
            return None
        items = [{k: item.get(k) for k in ("kind", "width", "height", "duration")} for item in self.post["items"]]
        return {"id": self.post["id"], "title": self.post["title"], "items": items}

    def snapshot(self) -> dict:
        source = None
        if self.source:
            source = {**media.describe(self.source), "id": self.source_id}
            del source["path"]
            source["converted"] = self.preview != self.source.path
            source["measured"] = self.measured
        still = self.still and {k: v for k, v in self.still.items() if k != "path"}
        link = self.link and {k: self.link[k] for k in ("title", "duration", "start")}
        results = [{k: v for k, v in r.items() if k != "path"} for r in self.results]
        return {
            "version": self.version,
            "source": source,
            "link": link,
            "post": self._show_post(),
            "shown": self.shown,
            "job": self.job,
            "error": self.error,
            "results": results,
            "signIns": self._show_sign_ins(),
            "browsers": self.browsers,
            "savedSignIns": browsers.saved(),
            "still": still,
            "gifs": [{k: v for k, v in r.items() if k != "path"} for r in self.gifs],
            "pictures": [self._show_picture(item) for item in list(self.pictures)],
        }

    def _show_picture(self, item: dict) -> dict:
        picture, result = item["picture"], item["result"]
        shown = {k: getattr(picture, k) for k in ("name", "kind", "width", "height", "size", "frames", "moves")}
        result = result and {k: v for k, v in result.items() if k != "path"}
        return {"id": item["id"], **shown, "result": result, "error": item["error"]}

    def touch(self, **changes) -> None:
        with self.changed:
            for key, value in changes.items():
                setattr(self, key, value)
            self.version += 1
            self.changed.notify_all()

    # ---- jobs, one at a time

    def begin(self, kind: str, label: str, work) -> None:
        with self.changed:
            if self.job:
                raise MediaError("Something is still running. Wait for it, or cancel it.")
            self.job = {"kind": kind, "label": label, "progress": None}
            self.runner = runner = Runner()
            self.error = None
            self.version += 1
            self.changed.notify_all()

        def run() -> None:
            error = None
            try:
                work(runner)
            except Cancelled:
                pass
            except MediaError as problem:
                error = {"message": str(problem), "kind": getattr(problem, "kind", ""), "during": kind}
            except Exception as problem:  # noqa: BLE001 - nothing may fail silently
                traceback.print_exc()
                error = {"message": f"Something went wrong: {problem}", "kind": "", "during": kind}
            self.touch(job=None, runner=None, error=error)

        threading.Thread(target=run, daemon=True).start()

    def progress(self, fraction: float | None, label: str | None = None) -> None:
        job = self.job
        if not job:
            return
        label = label or job["label"]
        new = None if fraction is None else round(fraction, 3)
        if new != job["progress"] or label != job["label"]:
            self.touch(job={**job, "progress": new, "label": label})

    # ---- opening videos

    def load(self, path: str, title: str | None = None) -> None:
        source = media.probe(path, title)
        source_id = uuid.uuid4().hex[:12]
        self.touch(source=source, source_id=source_id, preview=path, link=None, measured=False, still=None)
        threading.Thread(target=self._measure, args=(source, source_id), daemon=True).start()
        tidy_cache(keep=path)

    def _measure(self, source: media.Source, source_id: str) -> None:
        """Check how busy the footage is while the person is already looking at it."""
        busy = media.measure(source)
        if self.source_id == source_id:
            source.busy = busy
            self.touch(measured=True)

    def open_text(self, text: str, place: str = "video") -> None:
        """Open a link, or a file on this PC, in the tab it was given to: video, gif or images."""
        text = text.strip().strip('"')
        if links.is_link(text):
            self.begin("lookup", "Opening the link", lambda runner: self._open_link(text, place, runner))
        elif not text:
            raise MediaError("Paste a link first.")
        elif not Path(text).is_file():
            raise MediaError("That isn't a link or a file on this PC. Links start with https://")
        elif place == "images":
            self.open_pictures([text])
        elif place == "gif":
            self.open_for_gif(text, Path(text).name)
        else:
            self.begin("open", "Opening", lambda runner: self.load(str(Path(text))))

    def _open_link(self, url: str, place: str, runner: Runner) -> None:
        site = links.site_of(url)
        self.touch(post=None, link=None)
        if links.is_picture(url) or (place == "images" and not site):
            return self._get_pictures([{"url": url}], Path(unquote(urlparse(url).path)).stem, place, runner)
        if place == "images" and site == "youtube":
            raise MediaError("That's a video. Open it in the Video or GIF tab.")
        if site not in ("x", "reddit"):
            return self._get_video(links.look_up(url, CACHE, self.sign_ins.get(site), runner), runner)

        post = links.read_post(url, site, self.sign_ins.get(site), runner) | {"id": uuid.uuid4().hex[:12], "url": url}
        items, pick = post["items"], post.get("pick")
        pictures = [item for item in items if "url" in item]
        if place == "images" and not pictures:
            raise MediaError("That post has a video, not pictures. Open it in the Video or GIF tab.")
        if place == "images" or (place == "video" and len(pictures) == len(items)):
            return self._get_pictures(pictures, post["title"], "images", runner)
        if pick is None and len(items) > 1:
            return self.touch(post=post)
        self._open_item(post, pick or 0, place, runner)

    def _open_item(self, post: dict, number: int, place: str, runner: Runner) -> None:
        item, title = post["items"][number], post["title"]
        if len(post["items"]) > 1:
            title = f"{title[:50].strip()} {number + 1}"
        if "url" in item:
            return self._get_pictures([item], title, "gif" if place == "gif" else "images", runner)
        file = CACHE / "link.info.json"
        file.write_text(json.dumps(item["info"]), encoding="utf-8")
        link = {"url": post["url"], "title": title, "duration": float(item["duration"] or 0), "start": 0.0}
        self._get_video(link | {"info_file": str(file)}, runner)

    def choose_from_post(self, number: int | None, place: str) -> None:
        """Open one thing from the post on show, or with no number, all its pictures."""
        post = self.post
        if not post or (number is not None and not 0 <= number < len(post["items"])):
            raise MediaError("Paste the link again.")
        if number is None:
            pictures = [item for item in post["items"] if "url" in item]
            self.begin("lookup", "Getting the pictures", lambda runner: self._get_pictures(pictures, post["title"], "images", runner))
        else:
            self.begin("lookup", "Opening", lambda runner: self._open_item(post, number, place, runner))

    def _get_video(self, link: dict, runner: Runner) -> None:
        if link["duration"] > ASK_FOR_SECTION:
            return self.touch(link=link)
        self._download(link, None, runner)

    def _download(self, link: dict, section, runner: Runner) -> None:
        self.progress(None, "Downloading")
        cookies = self.sign_ins.get(links.site_of(link["url"]))
        path = links.download(link, section, CACHE, uuid.uuid4().hex[:12], cookies, runner, self.progress)
        self.load(path, link["title"])

    def _get_pictures(self, items: list[dict], title: str, place: str, runner: Runner) -> None:
        """Pictures from the web, for the Images tab, or one for the GIF tab."""
        picture_tools()
        failed = []
        for index, item in enumerate(items):
            many = len(items) > 1
            self.progress(index / len(items) if many else None, "Getting the pictures" if many else "Getting the picture")
            path = None
            try:
                path = links.fetch_picture(item["url"], CACHE / "pictures", runner)
                name = (f"{title[:50].strip()} {index + 1}" if many else title or "picture") + path.suffix
                if place == "gif":
                    return self._use_for_gif(str(path), name, runner)
                self.add_picture(str(path), name)
            except MediaError as problem:
                if path:
                    path.unlink(missing_ok=True)
                failed.append(str(problem))
        if len(failed) < len(items):
            self.touch(shown=self.shown + 1)
        if failed:
            raise MediaError(failed[0] + (f" {len(failed)} of {len(items)} didn't open." if len(items) > 1 else ""))

    def download_section(self, start: float | None, end: float | None) -> None:
        link = self.link
        if not link:
            raise MediaError("Paste the link again.")
        section = None
        if start is not None and end is not None:
            start, end = max(0.0, start), min(end, link["duration"])
            if end - start < 1:
                raise MediaError("The end has to come after the start.")
            section = (start, end)
        self.begin("download", "Downloading", lambda runner: self._download(link, section, runner))

    def choose_files(self, title: str, kinds: str, many: bool = False) -> list[str]:
        """The normal Windows file window. Tk needs a main thread, so it gets its own process."""
        code = (
            "import sys, tkinter as tk\n"
            "from tkinter import filedialog\n"
            "try:\n"
            "    import ctypes; ctypes.windll.shcore.SetProcessDpiAwareness(1)\n"
            "except Exception: pass\n"
            "root = tk.Tk(); root.withdraw(); root.attributes('-topmost', True)\n"
            "types = [(sys.argv[2].split('|')[0], sys.argv[2].split('|')[1]), ('All files', '*.*')]\n"
            "ask = filedialog.askopenfilenames if sys.argv[3] == 'many' else filedialog.askopenfilename\n"
            "found = ask(parent=root, title=sys.argv[1], filetypes=types)\n"
            "found = [found] if isinstance(found, str) else found\n"
            "sys.stdout.buffer.write('\\n'.join(found).encode('utf-8'))\n"
        )
        python = sys.executable.replace("pythonw.exe", "python.exe")
        result = subprocess.run(
            [python, "-c", code, title, kinds, "many" if many else "one"], capture_output=True, creationflags=NO_WINDOW
        )
        return [line for line in result.stdout.decode("utf-8").split("\n") if line.strip()]

    def convert_preview(self) -> None:
        source, source_id = self.source, self.source_id
        if not source or self.preview != source.path:
            return

        def work(runner: Runner) -> None:
            target = CACHE / f"{source_id}-preview.mp4"
            media.make_preview(source, target, runner, self.progress)
            if self.source_id == source_id:
                self.touch(preview=str(target))

        self.begin("preview", "Making a preview this window can play", work)

    # ---- pictures

    def add_picture(self, path: str, name: str) -> None:
        picture = picture_tools().look(path, name)
        item = {"id": uuid.uuid4().hex[:12], "picture": picture, "result": None, "error": ""}
        with self.changed:
            self.touch(pictures=[*self.pictures, item])

    def open_pictures(self, paths: list[str]) -> None:
        def work(runner: Runner) -> None:
            failed = []
            for index, path in enumerate(paths):
                if runner.cancelled:
                    raise Cancelled()
                self.progress(index / len(paths))
                try:
                    self.add_picture(path, Path(path).name)
                except MediaError as problem:
                    failed.append(f"{Path(path).name}: {problem}")
            if failed:
                raise MediaError(" ".join(failed[:3]) + (f" And {len(failed) - 3} more." if len(failed) > 3 else ""))

        self.begin("pictures", "Opening", work)

    def picture(self, item_id: str) -> dict:
        for item in self.pictures:
            if item["id"] == item_id:
                return item
        raise MediaError("That picture is no longer in the list.")

    def drop_pictures(self, item_id: str | None) -> None:
        """Take one picture, or all, off the list. Only copies made for dropping in are deleted."""
        with self.changed:
            gone = [i for i in self.pictures if item_id in (None, i["id"])]
            self.touch(pictures=[i for i in self.pictures if i not in gone])
        for item in gone:
            path = Path(item["picture"].path)
            if path.parent == CACHE / "pictures":
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass  # Still being shown. Cleared when Quickslop closes.

    def convert_pictures(self, to: str, level: int, limit: float, wish: dict) -> None:
        tools = picture_tools()
        if to not in tools.TARGETS:
            raise MediaError("Choose a format to convert to.")
        if not self.pictures:
            raise MediaError("Add a picture first.")
        items, wish = list(self.pictures), tools.Enhance(**wish)

        def work(runner: Runner) -> None:
            def stop() -> None:
                if runner.cancelled:
                    raise Cancelled()

            PICTURES.mkdir(parents=True, exist_ok=True)
            for index, item in enumerate(items):
                many = f"Converting {index + 1} of {len(items)}" if len(items) > 1 else "Converting"
                self.progress(index / len(items) if len(items) > 1 else None, many)
                stop()
                picture, error, result = item["picture"], "", None

                def detail(fraction: float, index=index, many=many) -> None:
                    if fraction < 1:
                        self.progress((index + fraction) / len(items), many.replace("Converting", "Adding detail"))
                    else:
                        self.progress(index / len(items) if len(items) > 1 else None, many)

                try:
                    data, result = tools.convert(picture, to, level, limit, wish, stop, detail)
                    stem = safe_name(Path(picture.name).stem)
                    target = free_path(PICTURES, stem, tools.TARGETS[to].ext)
                    target.write_bytes(data)
                    result |= {"path": str(target), "name": target.name}
                except MediaError as problem:
                    error = str(problem)
                except (OSError, ValueError, MemoryError) as problem:
                    traceback.print_exc()
                    error = f"This one couldn't be converted: {problem or 'not enough memory'}"
                item.update(result=result, error=error)
                self.touch()

        self.begin("convert", "Converting", work)

    def ai_preview(self, path: str, wish, part: tuple) -> bytes | None:
        """Only the newest one asked for is worth the graphics card's time. None means another took over."""
        with self.changed:
            self.ai_asked += 1
            mine = self.ai_asked

        def stop() -> None:
            if mine != self.ai_asked:
                raise Cancelled()

        try:
            with self.ai_turn:
                stop()
                return picture_tools().closeup(path, wish, part, stop)
        except Cancelled:
            return None

    def picture_results(self, item_id: str | None) -> list[str]:
        items = [self.picture(item_id)] if item_id else self.pictures
        paths = [i["result"]["path"] for i in items if i["result"] and Path(i["result"]["path"]).is_file()]
        if not paths:
            raise MediaError("Convert the pictures first. If you already did, the files have been moved.")
        return paths

    # ---- GIFs

    def open_for_gif(self, path: str, name: str) -> None:
        """Opens a video, or a picture, which can be either still or already moving."""
        tools = picture_tools()
        if Path(name).suffix.lower() not in tools.readable():
            return self.begin("open", "Opening", lambda runner: self.load(path, Path(name).stem))

        self.begin("open", "Opening", lambda runner: self._use_for_gif(path, name, runner))

    def _use_for_gif(self, path: str, name: str, runner: Runner) -> None:
        picture = picture_tools().look(path, name)
        if picture.moves:
            import gifs

            target = CACHE / f"{uuid.uuid4().hex[:12]}.mp4"
            gifs.as_video(path, target, runner)
            return self.load(str(target), Path(name).stem)
        shown = {"id": uuid.uuid4().hex[:12], "path": path, "title": Path(name).stem}
        self.touch(still=shown | {"width": picture.width, "height": picture.height}, link=None)

    def _gif_from(self, data: dict):
        import gifs

        still, source = self.still, self.source
        if not still and not source:
            raise MediaError("Open a video or picture first.")
        recipe = gifs.read_recipe(data, None if still else source.duration)
        return gifs, recipe, (still["path"] if still else source.path), (None if still else source)

    def make_gif(self, data: dict) -> None:
        tools, recipe, path, source = self._gif_from(data)
        title = source.title if source else self.still["title"]

        def work(runner: Runner) -> None:
            if self.sketch:
                self.sketch.cancel()  # The preview would only slow this down.
            PICTURES.mkdir(parents=True, exist_ok=True)
            target = free_path(PICTURES, safe_name(title), ".gif")
            done = tools.make(path, source, recipe, target, runner, self.progress)
            result = {"id": uuid.uuid4().hex[:12], "path": str(target), "name": target.name, **done}
            self.touch(gifs=[result, *self.gifs])

        self.begin("gif", "Starting", work)

    def sketch_gif(self, data: dict) -> bytes | None:
        """A small, quick version of the same GIF. A newer request replaces an older one."""
        import dataclasses

        tools, recipe, path, source = self._gif_from(data)
        recipe = dataclasses.replace(recipe, size=320, fps=min(recipe.fps, 15), limit_mb=0)
        runner = Runner()
        with self.changed:
            old, self.sketch = self.sketch, runner
        if old:
            old.cancel()
        with self.sketching, tempfile.TemporaryDirectory(prefix="quickslop-") as folder:
            if runner.cancelled:
                return None
            target = Path(folder) / "sketch.gif"
            try:
                tools.make(path, source, recipe, target, runner, lambda *_: None)
            except Cancelled:
                return None
            return target.read_bytes()

    # ---- making the clip

    def export(self, start: float, end: float, settings: Settings) -> None:
        source = self.source
        if not source:
            raise MediaError("Open a video first.")
        chosen = media.plan(source, start, end, settings)
        if not chosen["fits"]:
            raise MediaError("That's too long to look watchable at this size. Trim it first.")

        def work(runner: Runner) -> None:
            OUTPUT.mkdir(parents=True, exist_ok=True)
            target = free_path(OUTPUT, safe_name(source.title))
            media.export(source, chosen, settings, target, runner, self.progress)
            made = media.probe(str(target))
            result = {
                "id": uuid.uuid4().hex[:12],
                "path": str(target),
                "name": target.name,
                "size": made.size,
                "duration": made.duration,
                "label": media.rung_label({"short": min(made.width, made.height), "fps": made.fps}),
                "width": made.width,
                "height": made.height,
                "limit": settings.limit_mb,
                "shaped": bool(settings.size or settings.crop),
            }
            self.touch(results=[result, *self.results])

        self.begin("export", "Starting", work)

    def result(self, result_id: str) -> dict:
        for result in [*self.results, *self.gifs]:
            if result["id"] == result_id:
                if not Path(result["path"]).is_file():
                    raise MediaError("That file has been moved or deleted.")
                return result
        raise MediaError("That clip is no longer in the list.")

    def copy_to_clipboard(self, paths: list[str]) -> None:
        """Puts the files themselves on the clipboard, so Ctrl+V in Discord attaches them."""
        done = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command"]
            + ["Set-Clipboard -LiteralPath ($env:QUICKSLOP_FILES -split '\\|') -ErrorAction Stop"],
            env={**os.environ, "QUICKSLOP_FILES": "|".join(paths)},  # File names can't hold a |.
            capture_output=True,
            creationflags=NO_WINDOW,
        )
        if done.returncode:
            raise MediaError("Windows wouldn't copy the file. Use Show in folder and drag it in.")

    def set_sign_in(self, site: str, choice: dict | None) -> None:
        others = {key: value for key, value in self.sign_ins.items() if key != site}
        self.touch(sign_ins=others | ({site: choice} if choice else {}), error=None)

    def sign_in(self, how: str, site: str, link: str = "", place: str = "video") -> None:
        """Use a browser's sign-in for one site, then carry on with the link that was waiting for it, if any."""
        if how == "firefox" or browsers.signed_in(how, site):
            self.set_sign_in(site, {"browser": how} if how == "firefox" else {"window": how})
            if link:
                self.open_text(link, place)
            return
        name = next((b["name"] for b in self.browsers if b["id"] == how), None)
        if not name:
            raise MediaError("That browser isn't on this PC. Choose another one.")

        def work(runner: Runner) -> None:
            browsers.sign_in(how, site, runner)
            self.set_sign_in(site, {"window": how})
            if link:
                self.progress(None, "Opening the link")
                self._open_link(link, place, runner)

        where = browsers.SITES[site][0]
        self.begin("sign-in", f"Sign in to {where} in the {name} window, then close that window", work)

    def delete_sign_in(self, key: str) -> None:
        if self.job:
            raise MediaError("Something is still running. Wait for it, or cancel it.")
        try:
            browsers.forget(key)
        finally:
            self.touch(sign_ins={site: chosen for site, chosen in self.sign_ins.items() if chosen.get("window") != key})


app = App()


def read_place(data: dict) -> str:
    """Which tab asked."""
    place = str(data.get("place") or "video")
    if place not in ("video", "gif", "images"):
        raise ValueError("place")
    return place


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "Quickslop"

    def log_message(self, *args) -> None:
        pass

    # ---- plumbing

    def trusted(self) -> bool:
        """Only our own page may talk to us, not some other website you have open."""
        port = self.server.server_address[1]
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        origin = self.headers.get("Origin")
        return self.headers.get("Host") in hosts and (
            origin in {f"http://{host}" for host in hosts} or (origin is None and self.command != "POST")
        )

    def reply(self, data, status: int = 200) -> None:
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def refuse(self, status: int, message: str) -> None:
        self.close_connection = True
        self.reply({"error": message}, status)

    def send_file(self, path: Path, kind: str | None = None) -> None:
        """Sends a file, honouring Range so the player can jump around in it."""
        try:
            size = path.stat().st_size
            file = path.open("rb")
        except OSError:
            return self.refuse(404, "That file is gone.")
        with file:
            first, last, status = 0, size - 1, 200
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
            if match and any(match.groups()):
                if match[1]:
                    first, last = int(match[1]), min(int(match[2] or last), last)
                else:
                    first = max(0, size - int(match[2]))
                if first > last:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                status = 206
            self.send_response(status)
            guess = kind or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            self.send_header("Content-Type", guess)
            self.send_header("Content-Length", str(last - first + 1))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Cache-Control", "no-store")
            if status == 206:
                self.send_header("Content-Range", f"bytes {first}-{last}/{size}")
            self.end_headers()
            file.seek(first)
            left = last - first + 1
            while left > 0:
                chunk = file.read(min(262144, left))
                if not chunk:
                    self.close_connection = True
                    break
                self.wfile.write(chunk)
                left -= len(chunk)

    # ---- reading

    def do_GET(self) -> None:
        if not self.trusted():
            return self.refuse(403, "Not allowed.")
        try:
            self.route_get(urlparse(self.path))
        except (MediaError, ValueError) as problem:
            self.refuse(404, str(problem))
        except (ConnectionError, TimeoutError):
            self.close_connection = True  # The window moved on. That's normal.

    def route_get(self, url) -> None:
        parts = url.path.strip("/").split("/")
        if url.path == "/":
            return self.send_file(STATIC / "index.html", "text/html; charset=utf-8")
        if url.path == "/ping":
            return self.reply({"app": "quickslop"})
        if url.path == "/events":
            return self.events()
        if parts[0] == "static" and len(parts) == 2 and (STATIC / parts[1]).is_file():
            kinds = {".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml"}
            kind = kinds.get(Path(parts[1]).suffix)
            return self.send_file(STATIC / Path(parts[1]).name, kind and f"{kind}; charset=utf-8")
        if parts[0] == "media" and parts[-1] == app.source_id and app.source:
            return self.send_file(Path(app.preview), "video/mp4")
        if parts[0] == "result" and len(parts) == 2:
            try:
                path = Path(app.result(parts[1])["path"])
                return self.send_file(path, "image/gif" if path.suffix == ".gif" else "video/mp4")
            except MediaError as problem:
                return self.refuse(404, str(problem))
        if url.path == "/formats":
            tools = picture_tools()
            import upscale

            return self.reply({"targets": tools.targets(), "opens": tools.readable(), "ai": upscale.ready()})
        if url.path == "/openings":
            picture_tools()
            import gifs

            return self.reply([{"id": key, "name": value[0]} for key, value in gifs.OPENINGS.items()])
        if parts[0] == "picture" and len(parts) == 3:
            return self.show_picture(parts[1], parts[2], {k: v[0] for k, v in parse_qs(url.query).items()})
        if parts[0] == "post" and len(parts) == 3 and app.post and parts[1] == app.post["id"]:
            with app.thumb_slots:
                found = links.glimpse(app.post["items"][min(int(parts[2]), len(app.post["items"]) - 1)].get("thumb") or "")
            if not found:
                return self.refuse(404, "No picture of it.")
            self.send_response(200)
            self.send_header("Content-Type", found[0])
            self.send_header("Content-Length", str(len(found[1])))
            self.send_header("Cache-Control", "private, max-age=3600")
            self.end_headers()
            self.wfile.write(found[1])
            return
        if parts[0] == "thumb" and len(parts) == 3 and parts[1] == app.source_id and app.source:
            with app.thumb_slots:
                try:
                    image = media.thumbnail(app.source, float(parts[2]))
                except (ValueError, subprocess.TimeoutExpired):
                    image = b""
            self.send_response(200 if image else 404)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(image)))
            self.end_headers()
            self.wfile.write(image)
            return
        self.refuse(404, "Nothing here.")

    def show_picture(self, item_id: str, which: str, wish: dict) -> None:
        """before, after (enhanced) or result (the converted file), as something a browser can draw."""
        tools, item = picture_tools(), app.picture(item_id)
        picture = item["picture"]
        path, name = picture.path, picture.name
        if which == "result":
            path = name = app.picture_results(item_id)[0]
        kind = MOVING_TYPES.get(Path(name).suffix.lower())
        if picture.moves and kind and which in ("before", "result"):
            return self.send_file(Path(path), kind)  # As it is, so that it moves.
        wished = tools.Enhance(**read_wish(wish)) if which == "after" else tools.Enhance()
        part = tuple(min(1.0, max(0.0, float(v))) for v in wish["part"].split(",")) if wish.get("part") else None
        if part and len(part) != 4:
            raise ValueError("part of the picture")
        if wished.enlarge > 1 and wished.method != "stretch":
            body = app.ai_preview(path, wished, part or (0.0, 0.0, 1.0, 1.0))
            if body is None:
                return self.refuse(409, "A newer preview took over.")
        else:
            with app.thumb_slots:
                body = tools.closeup(path, wished, part) if part else tools.preview(path, wished, 200 if which == "thumb" else 1600)
        self.send_response(200)
        self.send_header("Content-Type", "image/webp")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store" if which == "result" else "private, max-age=3600")
        self.end_headers()
        self.wfile.write(body)

    def events(self) -> None:
        """Streams every state change to the window, and shows that it's still open."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        with app.changed:
            app.clients += 1
        try:
            seen = -1
            while True:
                with app.changed:
                    app.changed.wait_for(lambda: app.version != seen, timeout=5)
                    fresh = app.version != seen
                    seen = app.version
                    text = json.dumps(app.snapshot()) if fresh else ""
                self.wfile.write(f"data: {text}\n\n".encode() if fresh else b": still here\n\n")
                self.wfile.flush()
                time.sleep(0.08)  # At most a dozen updates a second.
        finally:
            with app.changed:
                app.clients -= 1
                app.last_seen = time.monotonic()

    # ---- acting

    def do_POST(self) -> None:
        if not self.trusted():
            return self.refuse(403, "Not allowed.")
        url = urlparse(self.path)
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if url.path == "/api/pictures/upload":
                query = parse_qs(url.query)
                return self.upload_picture(query.get("name", ["picture"])[0], length, "gif" in query)
            if url.path == "/api/upload":
                return self.upload(unquote(parse_qs(url.query).get("name", ["video.mp4"])[0]), length)
            if length > (4_000_000 if url.path.startswith("/api/gif/") else 100_000):
                return self.refuse(413, "Too much data.")
            data = json.loads(self.rfile.read(length) or b"{}")
            if url.path == "/api/gif/preview":
                return self.reply_gif(app.sketch_gif(data))
            self.reply(self.route_post(url.path, data) or {"ok": True})
        except MediaError as problem:
            self.reply({"error": str(problem)}, 400)
        except (ConnectionError, TimeoutError):
            self.close_connection = True
        except (ValueError, KeyError, TypeError) as problem:
            self.reply({"error": f"Bad request: {problem}"}, 400)

    def route_post(self, path: str, data: dict):
        if path == "/api/plan":
            if not app.source:
                raise MediaError("Open a video first.")
            return media.plan(app.source, float(data["start"]), float(data["end"]), read_settings(data))
        if path == "/api/export":
            return app.export(float(data["start"]), float(data["end"]), read_settings(data))
        if path == "/api/open":
            return app.open_text(str(data["text"]), read_place(data))
        if path == "/api/post/open":
            return app.choose_from_post(None if data.get("pictures") else int(data["number"]), read_place(data))
        if path == "/api/browse":
            chosen = app.choose_files("Choose a video", f"Videos|{VIDEO_TYPES}")
            return app.open_text(chosen[0]) if chosen else None
        if path == "/api/section":
            whole = data.get("all")
            return app.download_section(
                None if whole else float(data["start"]), None if whole else float(data["end"])
            )
        if path == "/api/cancel":
            runner = app.runner
            return runner.cancel() if runner else None
        if path == "/api/dismiss":
            return app.touch(link=None) if data.get("link") else app.touch(error=None)
        if path == "/api/preview":
            return app.convert_preview()
        if path == "/api/copy":
            return app.copy_to_clipboard([app.result(data["id"])["path"]])
        if path == "/api/reveal":
            target = app.result(data["id"])["path"]
            return desktop.show_in_folder(target)
        if path == "/api/sign-in":
            how, link, site = str(data.get("how") or ""), str(data.get("link") or ""), str(data.get("site") or "")
            link = link if links.is_link(link) else ""
            if site not in browsers.SITES:
                raise ValueError("site")
            if how == "file":
                chosen = app.choose_files("Choose your cookies.txt", "Cookies file|*.txt")
                if chosen:
                    app.set_sign_in(site, {"file": chosen[0]})
                    return app.open_text(link, read_place(data)) if link else None
                return app.touch()  # Puts the list back on the choice still in use.
            return app.sign_in(how, site, link, read_place(data)) if how else app.set_sign_in(site, None)
        if path == "/api/delete-sign-in":
            return app.delete_sign_in(str(data.get("browser") or ""))
        if path == "/api/gif/browse":
            kinds = " ".join(f"*{ext}" for ext in picture_tools().readable())
            chosen = app.choose_files("Choose a video or picture", f"Videos and pictures|{VIDEO_TYPES} {kinds}")
            return app.open_for_gif(chosen[0], Path(chosen[0]).name) if chosen else None
        if path == "/api/gif/export":
            return app.make_gif(data)
        if path == "/api/gif/close-picture":
            return app.touch(still=None)
        if path == "/api/pictures/browse":
            kinds = " ".join(f"*{ext}" for ext in picture_tools().readable())
            chosen = app.choose_files("Choose pictures", f"Pictures|{kinds}", many=True)
            return app.open_pictures(chosen) if chosen else None
        if path == "/api/pictures/remove":
            return app.drop_pictures(None if data.get("all") else str(data["id"]))
        if path == "/api/pictures/convert":
            limit, level = float(data.get("limit") or 0), int(data.get("level") or 0)
            if limit not in (0, 10, 20) or level not in (0, 1, 2):
                raise ValueError("size limit or quality")
            return app.convert_pictures(str(data["to"]), level, limit, read_wish(data))
        if path == "/api/pictures/copy":
            return app.copy_to_clipboard(app.picture_results(data.get("id")))
        if path == "/api/pictures/reveal":
            target = app.picture_results(data.get("id"))[-1]
            return desktop.show_in_folder(target)
        raise MediaError("Unknown request.")

    def reply_gif(self, body: bytes | None) -> None:
        if body is None:
            return self.reply({"replaced": True}, 409)  # A newer preview took over.
        self.send_response(200)
        self.send_header("Content-Type", "image/gif")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def upload_picture(self, name: str, length: int, for_gif: bool) -> None:
        if not 0 < length <= 1000 * media.MB:
            return self.refuse(400, f"{name} is empty." if length <= 0 else f"{name} is over 1 GB.")
        folder = CACHE / "pictures"
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"{uuid.uuid4().hex[:12]}{re.sub(r'[^.a-zA-Z0-9]', '', Path(name).suffix)[:8]}"
        left = length
        with target.open("wb") as file:
            while left > 0 and (chunk := self.rfile.read(min(1 << 20, left))):
                file.write(chunk)
                left -= len(chunk)
        try:
            if left:
                raise MediaError("It stopped arriving. Drop it in again.")
            if for_gif:
                app.open_for_gif(str(target), Path(name).name)
            else:
                app.add_picture(str(target), Path(name).name)
        except MediaError as problem:
            target.unlink(missing_ok=True)
            raise MediaError(f"{name}: {problem}") from None
        self.reply({"ok": True})

    def upload(self, name: str, length: int) -> None:
        """A video dropped on the window. Browsers hide its path, so it has to be copied in."""
        if length <= 0:
            return self.refuse(400, "That file is empty.")
        if shutil.disk_usage(CACHE).free < length + 500 * media.MB:
            return self.refuse(400, "There isn't enough free disk space to open that video.")
        target = CACHE / f"{uuid.uuid4().hex[:12]}{Path(name).suffix[:6]}"
        finished = threading.Event()
        outcome: dict = {}

        def work(runner: Runner) -> None:
            try:
                left = length
                with target.open("wb") as file:
                    while left:
                        if runner.cancelled:
                            raise Cancelled()
                        chunk = self.rfile.read(min(1 << 20, left))
                        if not chunk:
                            raise MediaError("The file stopped arriving. Drop it in again.")
                        file.write(chunk)
                        left -= len(chunk)
                        app.progress(1 - left / length)
                outcome["ok"] = True
            except BaseException:
                target.unlink(missing_ok=True)
                raise
            finally:
                finished.set()
            app.load(str(target), Path(name).stem)

        app.begin("upload", "Reading the video", work)
        finished.wait()
        if outcome:
            self.reply({"ok": True})
        else:
            self.refuse(400, "The video wasn't opened.")


def read_wish(data: dict) -> dict:
    enlarge = int(data.get("enlarge") or 1)
    if enlarge not in (1, 2, 4):
        raise ValueError("enlarging")
    method = str(data.get("method") or "stretch")
    if method not in ("stretch", "photo", "drawing"):
        raise ValueError("way of enlarging")
    ticked = {key: str(data.get(key)) in ("True", "1") for key in ("noise", "colour", "sharpen")}
    return {**ticked, "enlarge": enlarge, "method": method}


def read_settings(data: dict) -> Settings:
    limit = float(data.get("limit", 20))
    height = int(data.get("height") or 0)
    fps, sound = data.get("fps", "auto"), data.get("sound", "keep")
    if not 1 <= limit <= 4000 or height not in (0, *media.HEIGHTS):
        raise ValueError("size limit or resolution")
    size, crop = data.get("size"), data.get("crop")
    if size:
        size = tuple(round(float(side) / 2) * 2 for side in size)  # H.264 needs even sides.
        if len(size) != 2 or not all(16 <= side <= media.LARGEST for side in size):
            raise ValueError("width or height")
    if crop:
        left, top, wide, high = crop = tuple(float(share) for share in crop)
        if min(left, top) < 0 or min(wide, high) < 0.01 or max(left + wide, top + high) > 1.0001:
            raise ValueError("crop")
    if fps not in ("auto", "full", "half") or sound not in ("keep", "mix", "mute"):
        raise ValueError("frame rate or sound")
    return Settings(limit_mb=limit, height=height, fps=fps, sound=sound, size=size or None, crop=crop or None)


def open_window(url: str) -> None:
    if os.environ.get("QUICKSLOP_NO_WINDOW"):
        return
    for base in ("ProgramFiles(x86)", "ProgramFiles"):
        edge = Path(os.environ.get(base, "")) / "Microsoft/Edge/Application/msedge.exe"
        if edge.is_file():
            subprocess.Popen([str(edge), f"--app={url}", "--window-size=1200,880"])
            return
    webbrowser.open(url)


def already_running() -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/ping", timeout=1) as answer:
            return json.load(answer).get("app") == "quickslop"
    except (OSError, ValueError):
        return False


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False  # On Windows, reuse would let two copies share a port.

    def handle_error(self, request, client_address) -> None:
        if not isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            super().handle_error(request, client_address)


def main() -> None:
    if already_running():
        open_window(f"http://127.0.0.1:{PORT}/")
        return
    if sys.stdout is None:  # Started without a console: keep a log instead.
        sys.stdout = sys.stderr = open(ROOT / "quickslop.log", "w", encoding="utf-8", buffering=1)
    try:
        server = Server(("127.0.0.1", PORT), Handler)
    except OSError:
        server = Server(("127.0.0.1", 0), Handler)  # Another program has our port.
    CACHE.mkdir(parents=True, exist_ok=True)
    tidy_cache()  # Leftover downloads from last time.
    tidy_working_files()
    shutil.rmtree(CACHE / "pictures", ignore_errors=True)
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print("Quickslop is running at", url, flush=True)
    open_window(url)

    try:
        while True:
            time.sleep(1)
            with app.changed:
                idle = not app.clients and not app.job
                if idle and time.monotonic() - app.last_seen > CLOSE_AFTER:
                    break
                if app.job and not app.clients:
                    app.last_seen = time.monotonic()
    except KeyboardInterrupt:
        pass
    if app.runner:
        app.runner.cancel()
    server.shutdown()
    app.source = None
    tidy_cache()
    shutil.rmtree(CACHE / "pictures", ignore_errors=True)


if __name__ == "__main__":
    main()
