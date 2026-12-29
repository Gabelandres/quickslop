"""Reads what is in an X or Reddit post: videos, GIFs and pictures.

Runs as its own process (python posts.py <request as JSON>), because it uses yt-dlp's code, which is
large, changes weekly, and should be stoppable. It prints one JSON object:
{"title": ..., "items": [{"kind": "video" | "gif" | "picture", ...}]}, or {"error": ..., "why": ...}.
"""
from __future__ import annotations

import html
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

AGENT = "Quickslop (desktop app; one post at a time)"
PICTURE = re.compile(r"\.(jpe?g|png|webp|gif)$", re.I)


class Refused(Exception):
    """why is one of: sign-in, gone, empty."""

    def __init__(self, why: str, message: str = "") -> None:
        super().__init__(message or why)
        self.why = why


# ---------------------------------------------------------------- X


def read_x(url: str, tool) -> dict:
    match = re.search(r"/status(?:es)?/(\d+)(?:/(photo|video)/(\d+))?", urlparse(url).path)
    if not match:
        raise Refused("empty")
    number, _, wanted = match.groups()
    reader = tool.get_info_extractor("Twitter")
    status = reader._extract_status(number)
    if not status.get("user") and not status.get("extended_entities"):
        raise Refused("gone")
    # A post that only quotes another one shows that one's pictures and videos.
    shown = [status, status.get("quoted_status") or {}]
    found = next((media for media in ((s.get("extended_entities") or {}).get("media") for s in shown) if media), [])
    moving = [m for m in found if m.get("type") != "photo"]
    videos = []
    if moving or not found:  # Posts without media of their own can still hold a video in a card.
        reader._extract_status = lambda _: status  # Asked for already.
        try:
            videos = _entries(tool.extract_info(f"https://x.com/i/status/{number}", download=False))
        except Exception:
            if not any(m.get("type") == "photo" for m in found):
                raise
    by_id = {entry.get("id"): entry for entry in videos}
    items = []
    for media in found:
        address = media.get("media_url_https") or ""
        size = media.get("original_info") or {}
        if media.get("type") == "photo":
            stem, _, kind = address.rpartition(".")
            items.append({
                "kind": "picture", "url": f"{stem}?format={kind}&name=orig", "thumb": f"{stem}?format={kind}&name=small",
                "name": f"{stem.rpartition('/')[2]}.{kind}", "width": size.get("width"), "height": size.get("height"),
            })  # fmt: skip
        elif entry := by_id.get(media.get("id_str")):
            items.append(_moving(entry, "gif" if media.get("type") == "animated_gif" else "video", f"{address}?name=small"))
    if not found:
        items = [_moving(entry, "video", entry.get("thumbnail")) for entry in videos]
    name = (status.get("user") or {}).get("name") or ""
    text = re.sub(r"\s*https?://\S+", "", html.unescape(status.get("full_text") or status.get("text") or ""))
    text = re.sub(r"\s+", " ", text).strip()[:72]
    pick = int(wanted) - 1 if wanted else None
    if pick is not None and not (0 <= pick < len(items) and items[pick]["kind"] != "picture"):
        pick = None  # Links copied from a photo always end in /photo/1, so they mean the whole post.
    return {"title": " - ".join(part for part in (name, text) if part) or "X post", "items": items, "pick": pick}


# ---------------------------------------------------------------- Reddit


def read_reddit(url: str, tool) -> dict:
    # Reddit only shows posts to people who are signed in, but links straight to a video work for anyone.
    direct = re.match(r"https?://(?:v\.redd\.it|(?:www\.)?reddit\.com/video)/([a-z0-9]+)", url, re.I)
    if direct:
        return {"title": "Reddit video", "items": [_reddit_video(tool, direct.group(1))]}
    reader = tool.get_info_extractor("Reddit")
    if not reader._is_logged_in:
        raise Refused("sign-in")
    parts = urlparse(url)
    if re.search(r"^/(r|u|user)/[^/]+/s/", parts.path):  # From the Share button. It only points to the real link.
        parts = urlparse(reader._request_webpage(f"https://www.reddit.com{parts.path}", None).url)
    path = parts.path if parts.netloc.lower() != "redd.it" else f"/comments{parts.path}"
    match = re.search(r"(?:/(r|user|u)/([^/]+))?/(?:comments|gallery)/([a-z0-9]+)", path, re.I)
    if not match:
        raise Refused("empty")
    where, whose, number = match.groups()
    place = f"/{'user' if where == 'u' else where}/{whose}" if where else ""
    address = f"https://www.reddit.com{place}/comments/{number}"
    answer = _reddit_post(address, number, reader)
    post = answer[0]["data"]["children"][0]["data"]
    title = html.unescape(post.get("title") or "Reddit post")
    pictures = reddit_pictures(post)
    if pictures:
        return {"title": title, "items": pictures}
    ask = reader._download_json
    reader._download_json = lambda where, *rest, **more: answer if where.endswith("/.json") else ask(where, *rest, **more)
    entries = _entries(tool.extract_info(f"{address}/", download=False))
    return {"title": title, "items": [_moving(entry, "video", entry.get("thumbnail")) for entry in entries if entry.get("formats")]}


def _reddit_post(address: str, number: str, reader) -> list:
    data = reader._download_json(f"{address}/.json", number, expected_status=403)
    if not isinstance(data, list):
        raise Refused("sign-in" if data.get("reason") in ("private", "quarantined") else "gone")
    return data


def reddit_pictures(post: dict) -> list[dict]:
    """The pictures in a post, as Reddit describes it to someone signed in. Empty for a video."""
    for owner in (post, *(post.get("crosspost_parent_list") or [])):
        about = owner.get("media_metadata") or {}
        order = [item.get("media_id") for item in (owner.get("gallery_data") or {}).get("items") or []]
        items = [_gallery_item(key, about[key]) for key in (order or about) if key in about]
        items = [item for item in items if item]
        if items:
            return items
        url = html.unescape(owner.get("url_overridden_by_dest") or owner.get("url") or "")
        if PICTURE.search(urlparse(url).path):
            views = (((owner.get("preview") or {}).get("images") or [{}])[0].get("resolutions")) or []
            size = (((owner.get("preview") or {}).get("images") or [{}])[0].get("source")) or {}
            return [_picture(url, html.unescape(views[-1]["url"]) if views else url, size.get("width"), size.get("height"))]
    return []


def _gallery_item(key: str, about: dict) -> dict | None:
    if about.get("status") != "valid" or about.get("e") not in ("Image", "AnimatedImage"):
        return None
    full, kind = about.get("s") or {}, (about.get("m") or "image/jpg").rpartition("/")[2]
    views = about.get("p") or []
    thumb = html.unescape(views[min(2, len(views) - 1)]["u"]) if views else html.unescape(full.get("u") or full.get("gif") or "")
    return _picture(f"https://i.redd.it/{key}.{kind}", thumb, full.get("x"), full.get("y"))


def _picture(url: str, thumb: str, width=None, height=None) -> dict:
    name = urlparse(url).path.rpartition("/")[2]
    kind = "gif" if name.lower().endswith(".gif") else "picture"
    return {"kind": kind, "url": url, "thumb": thumb, "name": name, "width": width, "height": height}


def _reddit_video(tool, number: str) -> dict:
    info = tool.extract_info(f"https://v.redd.it/{number}/HLSPlaylist.m3u8", download=False)
    return _moving({**info, "title": "Reddit video", "id": number}, "video", info.get("thumbnail"))


# ---------------------------------------------------------------- shared


def _entries(info: dict) -> list[dict]:
    return [entry for entry in info.get("entries") or [] if entry] if info.get("_type") == "playlist" else [info]


def _moving(entry: dict, kind: str, thumb: str | None) -> dict:
    return {
        "kind": kind, "thumb": thumb or "", "width": entry.get("width"), "height": entry.get("height"),
        "duration": entry.get("duration"), "info": entry,
    }  # fmt: skip


def main() -> None:
    request = json.loads(sys.argv[1])
    sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
    import yt_dlp

    options = {"quiet": True, "no_warnings": True, "noprogress": True, "logger": _Quiet(), "noplaylist": False}
    if request.get("file"):
        options["cookiefile"] = request["file"]
    if request.get("browser"):
        options["cookiesfrombrowser"] = (request["browser"],)
    try:
        with yt_dlp.YoutubeDL(options) as tool:
            post = {"x": read_x, "reddit": read_reddit}[request["site"]](request["url"], tool)
            for item in post["items"]:
                if item.get("info"):
                    item["info"] = tool.sanitize_info(item["info"])
        if not post["items"]:
            raise Refused("empty")
    except Refused as problem:
        post = {"error": str(problem), "why": problem.why}
    except Exception as problem:  # noqa: BLE001 - yt-dlp has many kinds, and the app words them itself
        why = "empty" if "no video could be found" in str(problem).lower() else ""
        post = {"error": f"ERROR: {problem}", "why": why}
    sys.stdout.buffer.write(json.dumps(post, default=str).encode())


class _Quiet:
    debug = info = warning = error = staticmethod(lambda message: None)


if __name__ == "__main__":
    main()
