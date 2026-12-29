"""Gets the YouTube downloader and image tools ready, then opens Quickslop. Run by "Start Quickslop.bat"."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LIB = ROOT / "lib"
FRESH = ROOT / "lib-new"
STAMP = LIB / "updated.txt"
PACKAGES = ["yt-dlp[default]", "pillow", "pillow-heif", "resvg-py", "rawpy"]
MODULES = ["yt_dlp", "PIL", "pillow_heif", "resvg_py", "rawpy", "numpy"]
UPDATE_AFTER = 7 * 24 * 3600  # YouTube changes often, and old downloaders stop working.
VERSION = "Python {}.{}".format(*sys.version_info)  # The libraries only work with the version they came for.


def install() -> bool:
    """Install into a side folder and swap it in only once it works."""
    shutil.rmtree(FRESH, ignore_errors=True)
    pip = [sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check"]
    pip += ["--no-compile", "--retries", "1", "--timeout", "10", "--target", str(FRESH), *PACKAGES]
    check = [sys.executable, "-B", "-c", "import " + ", ".join(MODULES)]
    try:
        subprocess.run(pip, check=True)
        subprocess.run(check, check=True, env={**os.environ, "PYTHONPATH": str(FRESH)}, stdout=subprocess.DEVNULL)
        if LIB.exists():
            shutil.rmtree(LIB)
        FRESH.rename(LIB)
        STAMP.write_text(f"{time.strftime('%Y-%m-%d')} {VERSION}", encoding="utf-8")
        return True
    except (OSError, subprocess.CalledProcessError):
        return False
    finally:
        shutil.rmtree(FRESH, ignore_errors=True)


def main() -> int:
    if sys.version_info < (3, 10):
        print("Quickslop needs Python 3.10 or newer. Get it from python.org, then try again.")
        return 1
    sys.path.insert(0, str(ROOT))
    sys.dont_write_bytecode = True
    import app
    import media

    if not (media.FFMPEG and media.FFPROBE):
        print("Quickslop needs ffmpeg. Run Install.bat from Quickslop-installers.zip, or install it with")
        print("this command, then try again:\n")
        print("    winget install Gyan.FFmpeg\n")
        return 1

    if not app.already_running():
        made_for = STAMP.read_text(encoding="utf-8") if STAMP.exists() else ""
        have = all((LIB / name).is_dir() for name in MODULES) and ("Python" not in made_for or made_for.endswith(VERSION))
        age = time.time() - STAMP.stat().st_mtime if STAMP.exists() else UPDATE_AFTER + 1
        if age > UPDATE_AFTER or not have:
            print("Updating the YouTube downloader..." if have else "Getting the YouTube downloader and image tools. This takes a minute...")
            if not install() and not have:
                print("That didn't work, so links, images and GIFs won't work until you're online and start Quickslop again.")
                print("Shrinking videos from this PC still works.")
                time.sleep(4)

    windowless = Path(sys.executable).with_name("pythonw.exe")
    python = str(windowless if windowless.is_file() else sys.executable)
    detached = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([python, "-B", str(ROOT / "app.py")], cwd=ROOT, creationflags=detached, close_fds=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
