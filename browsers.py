"""Signing in to YouTube, X or Reddit with the browser someone chooses.

yt-dlp can read Firefox's sign-in directly. Chrome, Edge and the like lock theirs
so that only they can read it. For those, Quickslop keeps a separate profile: the
person signs in there once, in a normal window of that browser, and the browser
itself hands over that one site's cookies when something is downloaded.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

from media import Cancelled, MediaError, Runner

PROFILES = Path(os.environ.get("QUICKSLOP_PROFILES") or Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Quickslop/sign-in")
SITES = {
    # id: name, sign-in page, where its cookies belong, and the ones it only sets for an account.
    "youtube": ("YouTube", "https://accounts.google.com/ServiceLogin?service=youtube&continue=https%3A%2F%2Fwww.youtube.com%2F",
        ("youtube.com",), {"SAPISID", "__Secure-1PAPISID", "__Secure-3PAPISID"}),
    "x": ("X", "https://x.com/i/flow/login", ("x.com", "twitter.com"), {"auth_token"}),
    "reddit": ("Reddit", "https://www.reddit.com/login/", ("reddit.com",), {"reddit_session"}),
}  # fmt: skip
KNOWN = {  # program: id, name
    "msedge.exe": ("edge", "Microsoft Edge"),
    "chrome.exe": ("chrome", "Google Chrome"),
    "firefox.exe": ("firefox", "Firefox"),
    "brave.exe": ("brave", "Brave"),
    "opera.exe": ("opera", "Opera"),
    "vivaldi.exe": ("vivaldi", "Vivaldi"),
}
QUIET = ["--no-first-run", "--no-default-browser-check", "--disable-sync", "--disable-background-mode"]


def installed() -> dict[str, dict]:
    """The browsers on this PC that Quickslop knows, as id: name and program."""
    found = {}
    for command in _registered():
        program = Path(command.strip().split('"')[1] if command.strip().startswith('"') else command.strip())
        if program.name.lower() == "launcher.exe":  # Opera starts itself through a helper.
            program = program.with_name("opera.exe")
        known = KNOWN.get(program.name.lower())
        if known and known[0] not in found and program.is_file():
            found[known[0]] = {"name": known[1], "program": str(program)}
    order = [key for key, _ in KNOWN.values()]
    return dict(sorted(found.items(), key=lambda item: order.index(item[0])))


def _registered() -> list[str]:
    """The start command of every browser that Windows lists."""
    try:
        import winreg
    except ImportError:
        return []
    commands = []
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(root, r"SOFTWARE\Clients\StartMenuInternet") as names:
                for index in range(winreg.QueryInfoKey(names)[0]):
                    try:
                        commands.append(winreg.QueryValue(names, winreg.EnumKey(names, index) + r"\shell\open\command"))
                    except OSError:
                        pass
        except OSError:
            pass
    return [command for command in commands if command]


def _browser(key: str) -> dict:
    browser = installed().get(key)
    if not browser:
        raise MediaError("That browser isn't on this PC any more. Choose another one.")
    return browser


def _mark(key: str, site: str) -> Path:
    """A file that says someone finished signing in to this site."""
    return PROFILES / key / ("signed-in" if site == "youtube" else f"signed-in-{site}")


def signed_in(key: str, site: str) -> bool:
    return _mark(key, site).is_file()


def sign_in(key: str, site: str, runner: Runner) -> None:
    """Open a sign-in window and wait until it's closed. Raises if nobody signed in."""
    import desktop

    browser, profile = _browser(key), PROFILES / key
    site_name, page, _, proof = SITES[site]
    profile.mkdir(parents=True, exist_ok=True)
    _mark(key, site).unlink(missing_ok=True)
    proc = runner.start(
        [browser["program"], f"--user-data-dir={profile}", *QUIET, "--new-window", page],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    desktop.show_program(proc.pid)
    proc.wait()
    try:
        runner.done(proc)
        if not any(cookie["name"] in proof for cookie in _cookies(key, site)):
            raise MediaError(f"You weren't signed in to {site_name} when that window closed. Choose {browser['name']} to try again.")
    except (Cancelled, MediaError):
        if not any(signed_in(key, other) for other in SITES):
            forget(key)  # Don't keep a half-finished sign-in.
        raise
    _mark(key, site).touch()


def saved() -> list[dict]:
    """Every browser that Quickslop still keeps a profile for, even if it's no longer on this PC."""
    return [
        {"id": key, "name": name, "sites": [about[0] for site, about in SITES.items() if signed_in(key, site)]}
        for key, name in KNOWN.values() if (PROFILES / key).is_dir()
    ]  # fmt: skip


def forget(key: str) -> None:
    """Delete Quickslop's own profile for this browser, and every sign-in with it."""
    name = {known: name for known, name in KNOWN.values()}.get(key)
    if not name:
        raise MediaError("That sign-in isn't one of Quickslop's.")
    profile = PROFILES / key
    for site in SITES:
        _mark(key, site).unlink(missing_ok=True)
    for _ in range(15):  # A browser that has just closed holds on to its files for a moment.
        shutil.rmtree(profile, ignore_errors=True)
        if not profile.exists():
            return
        time.sleep(0.2)
    raise MediaError(f"Couldn't delete all of the {name} sign-in. Close its sign-in window, then try again.")


def save_cookies(key: str, site: str, target: Path) -> None:
    """Write one site's cookies where yt-dlp can read them. Whoever calls this deletes the file."""
    lines = ["# Netscape HTTP Cookie File"]
    for cookie in _cookies(key, site):
        domain = cookie["domain"]
        http_only = "#HttpOnly_" if cookie.get("httpOnly") else ""
        yes = lambda value: "TRUE" if value else "FALSE"  # noqa: E731
        lines.append("\t".join([
            http_only + domain, yes(domain.startswith(".")), cookie["path"], yes(cookie.get("secure")),
            str(max(0, int(cookie.get("expires") or 0))), cookie["name"], cookie["value"],
        ]))  # fmt: skip
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")


def belongs(host: str, places: tuple[str, ...]) -> bool:
    host = host.lower().lstrip(".")
    return any(host == place or host.endswith(f".{place}") for place in places)


def _cookies(key: str, site: str) -> list[dict]:
    found = _ask(key, "Storage.getCookies").get("cookies", [])
    return [cookie for cookie in found if belongs(cookie["domain"], SITES[site][2])]


def _ask(key: str, method: str, details: dict | None = None) -> dict:
    """Start the browser unseen on Quickslop's own profile, and ask it one thing.

    It answers over a private pipe, which no other program can listen in on.
    """
    import msvcrt

    browser = _browser(key)
    their_in, our_out = os.pipe()
    our_in, their_out = os.pipe()
    handles = [msvcrt.get_osfhandle(end) for end in (their_in, their_out)]
    for handle in handles:
        os.set_handle_inheritable(handle, True)
    command = [browser["program"], "--headless=new", f"--user-data-dir={PROFILES / key}", *QUIET]
    command += ["--remote-debugging-pipe", f"--remote-debugging-io-pipes={handles[0]},{handles[1]}", "about:blank"]
    trouble = MediaError(f"{browser['name']} didn't hand over the sign-in. Close its sign-in window if it's open, then try again.")
    try:
        proc = subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            startupinfo=subprocess.STARTUPINFO(lpAttributeList={"handle_list": handles}),
        )  # fmt: skip
    except OSError:
        os.close(our_out), os.close(our_in)
        raise trouble from None
    finally:
        os.close(their_in), os.close(their_out)
    patience = threading.Timer(20, proc.kill)
    patience.start()
    try:
        answer = _talk(our_out, our_in, 1, method, details or {})
        _talk(our_out, our_in, 2, "Browser.close", {})
        proc.wait()
        return answer
    except (OSError, EOFError, ValueError):
        raise trouble from None
    finally:
        patience.cancel()
        os.close(our_out), os.close(our_in)
        if proc.poll() is None:
            proc.kill()


def _talk(out: int, into: int, number: int, method: str, details: dict) -> dict:
    """Messages are JSON, each ending in a zero byte."""
    os.write(out, json.dumps({"id": number, "method": method, "params": details}).encode() + b"\0")
    waiting = b""
    while True:
        while b"\0" not in waiting:
            more = os.read(into, 1 << 16)
            if not more:
                raise EOFError
            waiting += more
        message, waiting = waiting.split(b"\0", 1)
        answer = json.loads(message)
        if answer.get("id") == number:
            if "error" in answer:
                raise ValueError(answer["error"])
            return answer["result"]
