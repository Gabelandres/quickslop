"""Builds the two downloads for a release: python packaging/build.py <folder to work in>

Quickslop-full.zip        runs as it is, with its own Python, libraries, ffmpeg, Node.js and upscaler
Quickslop-installers.zip  the installers for running from the source code, and a script that runs them
"""
import hashlib
import os
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PYTHON, NODE = "3.14.11", "v26.15.1"
GITHUB = "https://github.com"
# What to fetch, and its SHA-256 where the file never changes. BtbN renews ffmpeg's daily.
DOWNLOADS = {
    f"python-{PYTHON}-amd64.exe": (f"https://www.python.org/ftp/python/{PYTHON}/python-{PYTHON}-amd64.exe",
        "6151191bc5710e215e92edd214056313415330105e563c8028b78054539dabae"),
    f"cpython-{PYTHON}-standalone.tar.gz": (f"{GITHUB}/astral-sh/python-build-standalone/releases/download/20261215/"
        f"cpython-{PYTHON}%2B20261215-x86_64-pc-windows-msvc-install_only_stripped.tar.gz",
        "2f672c11688b2da2978d8cdad544ae6b8260e015a913f0890b57855da0d7a69d"),
    f"node-{NODE}-x64.msi": (f"https://nodejs.org/dist/{NODE}/node-{NODE}-x64.msi",
        "23756b66f3818ec4a8eeb205eb7088c9559b126444cb1f63351bbe9dce78ff82"),
    f"node-{NODE}-win-x64.zip": (f"https://nodejs.org/dist/{NODE}/node-{NODE}-win-x64.zip",
        "d2547f11d5f9b9d227c73ae32ce7c47ea9acfdf1fe77421268909c5e0c37de1e"),
    "ffmpeg-n8.1-latest-win64-gpl-shared-8.1.zip": (f"{GITHUB}/BtbN/FFmpeg-Builds/releases/download/latest/"
        "ffmpeg-n8.1-latest-win64-gpl-shared-8.1.zip", ""),
    "realesrgan-ncnn-vulkan-20220424-windows.zip": (f"{GITHUB}/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/"
        "realesrgan-ncnn-vulkan-20220424-windows.zip",
        "abc02804e17982a3be33675e4d471e91ea374e65b70167abc09e31acb412802d"),
}  # fmt: skip
APP = ["*.py", "*.md", "LICENSE", "Start Quickslop.bat", "static/*", "tests/*.py"]


def fetch(folder: Path) -> dict[str, Path]:
    folder.mkdir(parents=True, exist_ok=True)
    for name, (url, wanted) in DOWNLOADS.items():
        file = folder / name
        if not file.exists():
            print("Downloading", name, flush=True)
            urllib.request.urlretrieve(url, file)
        found = hashlib.sha256(file.read_bytes()).hexdigest()
        if wanted and found != wanted:
            sys.exit(f"{name} isn't the file it should be: {found}")
    return {name.split("-")[0] + Path(name).suffix: folder / name for name in DOWNLOADS}


def members(archive: Path, inside: str, target: Path, skip: tuple[str, ...] = ()) -> None:
    """Unpack the files directly under a folder of a zip, or below it."""
    with zipfile.ZipFile(archive) as packed:
        for item in packed.infolist():
            path = item.filename
            if item.is_dir() or inside not in path or path.endswith(skip or ("\0",)):
                continue
            file = target / path.split(inside, 1)[1]
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(packed.read(item))


def copy_app(target: Path) -> None:
    for pattern in APP:
        for file in ROOT.glob(pattern):
            (target / file.relative_to(ROOT)).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(file, target / file.relative_to(ROOT))


def build_full(files: dict[str, Path], app: Path) -> None:
    shutil.rmtree(app, ignore_errors=True)
    copy_app(app)
    with tarfile.open(files["cpython.gz"]) as packed:
        packed.extractall(app, filter="data")  # Unpacks to python/
    members(files["ffmpeg.zip"], "/bin/", app / "tools", ("ffplay.exe",))
    members(files["node.zip"], "/node.exe", app / "tools" / "node.exe")
    members(files["realesrgan.zip"], "models/", app / "upscaler/models")
    for name in ("realesrgan-ncnn-vulkan.exe", "vcomp140.dll"):
        with zipfile.ZipFile(files["realesrgan.zip"]) as packed:
            packed.extract(name, app / "upscaler")
    add_licences(files, app / "licenses")
    # Quickslop's own launcher fetches the libraries, exactly as it does on any other PC.
    code = "import launch, sys; sys.exit(not launch.install())"
    clean = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    subprocess.run([app / "python/python.exe", "-B", "-c", code], cwd=app, env=clean, check=True)
    shutil.rmtree(app / "lib/bin", ignore_errors=True)  # Unused, and they hold this PC's folder names.
    for cache in list(app.rglob("__pycache__")):
        shutil.rmtree(cache, ignore_errors=True)


def add_licences(files: dict[str, Path], target: Path) -> None:
    shutil.copytree(ROOT / "packaging/licenses", target)
    for archive, name in (("ffmpeg.zip", "/LICENSE.txt"), ("node.zip", "/LICENSE")):
        with zipfile.ZipFile(files[archive]) as packed:
            found = next(n for n in packed.namelist() if n.count("/") == 1 and n.endswith(name))
            (target / f"{archive[:-4]}.txt").write_bytes(packed.read(found))


def zip_folder(folder: Path, target: Path, top: str) -> None:
    target.unlink(missing_ok=True)
    done = {".zip", ".exe", ".msi"} if top == "" else set()  # These barely shrink.
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as packed:
        for file in sorted(folder.rglob("*")):
            if file.is_file():
                how = zipfile.ZIP_STORED if file.suffix in done else zipfile.ZIP_DEFLATED
                packed.write(file, Path(top) / file.relative_to(folder), how)
    print(f"{target.name}: {target.stat().st_size / 1e6:.0f} MB, SHA-256 {hashlib.sha256(target.read_bytes()).hexdigest()}")


def main() -> None:
    work = Path(sys.argv[1]).resolve()
    files = fetch(work / "downloads")
    build_full(files, work / "Quickslop")
    installers = work / "installers"
    shutil.rmtree(installers, ignore_errors=True)
    installers.mkdir()
    for name in ("python.exe", "node.msi", "ffmpeg.zip", "realesrgan.zip"):
        shutil.copyfile(files[name], installers / files[name].name)
    for file in (ROOT / "packaging/Install.bat", ROOT / "packaging/install.ps1", ROOT / "REQUIREMENTS.md", ROOT / "THIRD-PARTY.md"):
        shutil.copyfile(file, installers / file.name)
    add_licences(files, installers / "licenses")
    zip_folder(work / "Quickslop", work / "Quickslop-full.zip", "Quickslop")
    zip_folder(installers, work / "Quickslop-installers.zip", "")


if __name__ == "__main__":
    main()
