# What you need to run Quickslop

## With Quickslop-full.zip

Nothing to install. Your PC needs:

| | Needed |
| --- | --- |
| Windows | 10 or 11, 64-bit, on an Intel or AMD processor |
| Free space | About 1.5 GB, more while working on long videos |
| Browser | Microsoft Edge, which comes with Windows. Without it, Quickslop opens in your usual browser. |
| Graphics card | Only for AI enlarging: one that supports Vulkan, with its normal driver. An NVIDIA or AMD card takes seconds. Graphics built into the processor can take minutes. |
| Internet | Only for links and library updates |
| An account | For Reddit posts, and when YouTube or X asks for it. Works with Edge, Chrome, Firefox, Brave, Opera or Vivaldi. |

## With the source code

The same PC, plus these. `Quickslop-installers.zip` holds all of them, and its **Install.bat** sets them up.

| What | Version | Used for | Official page |
| --- | --- | --- | --- |
| Python | 3.10 or newer, tested with 3.11 and 3.14 | Running Quickslop | [python.org](https://www.python.org/downloads/windows/) |
| ffmpeg and ffprobe | 7 or newer, a "gpl" or "full" build | All video and GIF work, some image formats | [BtbN builds](https://github.com/BtbN/FFmpeg-Builds/releases) |
| Node.js | A current LTS version | YouTube links only | [nodejs.org](https://nodejs.org/en/download) |
| Real-ESRGAN (ncnn, Vulkan) | v0.2.5.0 | AI enlarging only | [Real-ESRGAN releases](https://github.com/xinntao/Real-ESRGAN/releases/tag/v0.2.5.0) |

Quickslop fetches its Python libraries by itself the first time it starts: yt-dlp, Pillow, pillow-heif, resvg-py, rawpy and NumPy.

### Setting it up by hand

- **Python:** tick **Add python.exe to PATH** while installing.
- **ffmpeg:** put it on your PATH, or copy everything from its `bin` folder into a `tools` folder next to `app.py`.
- **Node.js:** the normal installer is enough.
- **Real-ESRGAN:** unzip it into a folder named `upscaler` next to `app.py`, so that `upscaler\realesrgan-ncnn-vulkan.exe` and `upscaler\models` are there.
