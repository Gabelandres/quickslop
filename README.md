# Quickslop

A Windows app that gets clips, images and GIFs ready for Discord: small enough to send, and still good to look at. Everything runs on your PC. Nothing is uploaded.

- **Video:** fits a replay or YouTube video under 20 MB, or any limit you type. Trim, crop, resize, and see how good it will look before you make it.
- **GIF:** loops the parts you choose at the speeds you choose, with a white caption bar and meme openings. Works with pictures too.
- **Images:** converts between nearly all formats, fits them under a size limit, cleans them up, and enlarges them with AI.

## Get it

Go to [Releases](../../releases/latest) and pick one:

| Download | For |
| --- | --- |
| `Quickslop-full.zip` | **Most people.** Everything is inside and nothing needs installing. Unzip it, then double-click **Start Quickslop.bat**. |
| `Quickslop-installers.zip` | Running from this source code. It holds the installers for everything in [REQUIREMENTS.md](REQUIREMENTS.md). Unzip it and run **Install.bat**, then download the code and double-click **Start Quickslop.bat**. |

Unzip into a normal folder such as Documents, not Program Files. Windows may warn about a file from the internet the first time: choose **More info**, then **Run anyway**.

## Video

1. Paste a YouTube link, choose a video, or drop one onto the window.
2. Trim it if you want. The coloured bands under the timeline show how long the clip can be at each quality; click one to trim to it.
3. Change the settings if you want:
   - **Size limit** starts at 20 MB. **Custom** takes any number up to 4000.
   - **Resolution** picks itself. Choose one, or **Custom size** for an exact width and height.
   - **Crop** puts a box on the video. Drag it, or its edges, over the part to keep.
4. Press **Make the clip**, then **Copy**, and paste it into a Discord chat with Ctrl+V.

Shortcuts: Space plays, I and O set the start and end, the arrow keys move one second (five with Shift).

## GIF

1. Open a video, link or picture.
2. For a video, pick the part to loop. Drag its edges, or play the video and press **Start here** and **End here**. Click the slim strip to jump to another moment, and scroll on the timeline to zoom.
3. Each part has its own speed (0.1× to 8×), repeats and direction. **Add another part** joins more of them, in the order listed.
4. For a picture, set how long the GIF lasts.
5. Type a caption to get a white bar at the top or bottom, and choose an opening if you want one.

GIFs can be up to 60 seconds. They grow quickly, so a clip over ten seconds or so usually looks better as a video.

## Images

Add any number of images, pick a format, and press **Convert**. With a size limit on, Quickslop keeps the best quality that fits and only makes the picture smaller if it has to.

**Enhance** cleans up noise, colour and softness; drag the line to compare. **Enlarge** makes a picture 2 or 4 times bigger:

- **AI: photo or game** and **AI: anime or art** redraw fine detail, which suits small or blurry pictures. The preview shows a close-up; click the little map to look elsewhere. The AI guesses what's missing, so small text and distant faces can come out wrong.
- **Simple stretch** is quick, but adds no detail.

What it handles:

- **Opens:** JPG, PNG, WebP, GIF, AVIF, HEIC, JPEG XL, TIFF, BMP, SVG, PSD, camera RAW files and many more.
- **Saves:** JPG, PNG, WebP, GIF, AVIF, HEIC, JPEG XL, JPEG 2000, TIFF, BMP, ICO, ICNS, PDF, TGA, DDS, QOI, PPM, PCX and EPS.
- Converted images leave out the location and camera details stored in photos.

## Good to know

- **Where things go:** clips are saved in `Videos\Quickslop`, images and GIFs in `Pictures\Quickslop`. Your originals are never changed.
- **Going online:** Quickslop only does that for YouTube links and to update its libraries once a week.
- **How long can a clip be?** For typical 60 fps gameplay in 20 MB: about 0:50 at 1080p60, 1:45 at 720p60, 3:00 at 720p30, 4:50 at 480p. Quickslop samples each video and adjusts these, since calm footage can run longer.
- **YouTube asks you to sign in?** That's up to YouTube, and most links don't need it. Choose your browser under the link:
  - **Edge, Chrome, Brave, Opera or Vivaldi** opens a separate sign-in window. Sign in to YouTube there, then close it. You only do this once. Quickslop never sees your password. The sign-in stays on this PC in `%LOCALAPPDATA%\Quickslop\sign-in`, and **Delete** next to it under **Saved sign-ins** removes it.
  - **Firefox** uses the account you're already signed in to there.
  - **A cookies.txt file** exported from any browser works too. That file works like a password, so keep it private.
  - YouTube can restrict accounts that are used with download tools, so a spare account is safer than your main one.
- **YouTube links stop working?** Close Quickslop and start it again. It updates the downloader once a week; delete `lib\updated.txt` to update right away.
- Only download videos you're allowed to use.

## Files

| File | Does |
| --- | --- |
| `launch.py` | Checks for ffmpeg, installs or updates the libraries in `lib`, starts the app |
| `app.py` | Local server and window, reachable only from this PC |
| `media.py` | Video quality planning and ffmpeg encoding |
| `images.py` | Image conversion, size limits and enhancement |
| `upscale.py` | AI enlarging |
| `gifs.py` | GIFs: parts, speeds, captions and openings |
| `links.py` | YouTube downloads |
| `browsers.py` | Signing in to YouTube with the browser you choose |
| `desktop.py` | Brings folders and sign-in windows to the front |
| `static/` | The interface |
| `tests/` | `python -m unittest discover tests`, after starting Quickslop once |

## Licence

Quickslop's own code is under the [MIT licence](LICENSE). The other programs and libraries it uses keep their own licences, listed in [THIRD-PARTY.md](THIRD-PARTY.md).
