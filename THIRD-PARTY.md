# Programs and libraries Quickslop uses

Quickslop runs these as separate programs, or loads them as Python libraries. Each keeps its own licence. The two release downloads include them unchanged, with the main licence texts in their `licenses` folder.

| Name | Licence | Source code |
| --- | --- | --- |
| ffmpeg, "gpl" build by BtbN, which includes x264 and x265 | GPL v3 | [FFmpeg](https://github.com/FFmpeg/FFmpeg), at the commit that `ffmpeg -version` shows, and [the build scripts](https://github.com/BtbN/FFmpeg-Builds) with the source of everything in it |
| Python | PSF License | [CPython](https://github.com/python/cpython), [standalone builds](https://github.com/astral-sh/python-build-standalone) |
| Node.js | MIT | [nodejs/node](https://github.com/nodejs/node) |
| Real-ESRGAN and its models | BSD 3-Clause | [Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN) |
| realesrgan-ncnn-vulkan | MIT | [Real-ESRGAN-ncnn-vulkan](https://github.com/xinntao/Real-ESRGAN-ncnn-vulkan) |
| ncnn | BSD 3-Clause | [Tencent/ncnn](https://github.com/Tencent/ncnn) |
| yt-dlp | Unlicense | [yt-dlp](https://github.com/yt-dlp/yt-dlp) |
| Pillow | MIT-CMU | [Pillow](https://github.com/python-pillow/Pillow) |
| pillow-heif, which includes libheif, libde265 and x265 | BSD 3-Clause, LGPL v3 and GPL v2 | [pillow_heif](https://github.com/bigcat88/pillow_heif) |
| resvg-py | MIT | [resvg-py](https://github.com/baseplate-admin/resvg-py) |
| rawpy, which includes LibRaw | MIT, LGPL v2.1 or CDDL | [rawpy](https://github.com/letmaik/rawpy) |
| NumPy | BSD 3-Clause | [NumPy](https://github.com/numpy/numpy) |

The Python libraries come with their own licence files, in the `.dist-info` folders inside `lib`.
