---
name: homebrew-slim-ffmpeg-imagemagick
description: "Homebrew's ffmpeg and imagemagick are now slim builds; the complete ones are the keg-only ffmpeg-full and imagemagick-full. Since 2026-12-17 the ffmpeg and magick commands here are the slim ones (no drawtext, subtitles, zscale, soxr, libwebp; no PDF, EXR, RAW), and the complete builds are installed beside them under /opt/homebrew/opt; brew uninstall autoremoves dependencies unless HOMEBREW_NO_AUTOREMOVE=1"
metadata:
  type: reference
  model: Claude Code, claude-fable-5-2, max effort
---

Homebrew split two formulae. `ffmpeg` and `imagemagick` are slim builds; `ffmpeg-full` and `imagemagick-full` carry what the old ones had, and both are keg-only, so they are not on `PATH` until linked.

**This Mac, as of 2026-12-17 02:40.** Before that night it had ffmpeg 7.1.1 and ImageMagick 7.1.1-47, both complete. A `brew install synfig` from a Claude Code subagent upgraded them to the slim 9.1 and 7.1.2-38 (see [[homebrew-python-default-takeover]]). Removing Synfig afterwards with `brew uninstall` also removed, by Homebrew's automatic autoremove, every library only the old ffmpeg and ImageMagick had needed (libass, zimg, libsoxr, rubberband, libvidstab, tesseract, leptonica, openexr, libomp, theora, speex, xvid and more). Derek then allowed the complete builds to be installed, and they are: `ffmpeg-full` 9.1 and `imagemagick-full` 7.1.2-38, 57 formulae in all, with `python3` untouched. They are keg-only, so **the `ffmpeg` and `magick` commands on `PATH` are still the slim ones**. Until they are switched over, call the complete builds by path:

```sh
/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg
/opt/homebrew/opt/ffmpeg-full/bin/ffprobe
/opt/homebrew/opt/imagemagick-full/bin/magick
```

Checked on the complete builds: `drawtext`, `subtitles`, `zscale`, `vidstabdetect`, the `soxr` resampler and the `libwebp` encoder are present, and `magick` lists `gslib`, `ps`, `openexr`, `raw`, `jp2`, `jxl`, `fontconfig` and `rsvg`. The `tesseract` command is back on `PATH`.

**What the slim builds lack**

- `ffmpeg` 9.1 is built with `libx264 libx265 libvpx libsvtav1 libdav1d libopus libmp3lame libvmaf videotoolbox audiotoolbox` and nothing else. Missing: the `drawtext`, `subtitles`, `zscale` and `vidstab` filters, the `soxr` resampler, and the `libwebp` encoder. The native encoders and filters still work (`aac`, `gif`, `palettegen`, `loudnorm`, `ebur128`, `xfade`, `overlay`, `scale`).
- `magick` has `bzlib freetype heic jng jpeg lcms ltdl lzma png tiff webp xml zlib zstd`. Missing: fontconfig (fonts by name), Ghostscript (PDF and PostScript), OpenEXR, RAW, JPEG 2000, JPEG XL.

**Who uses the missing parts** (a grep of tracked files, not a run): `audio-post` in this repo (`resampler=soxr`), the home soda machine's marketing video (`drawtext`, `subtitles=`, `zscale`), Short Big Words (`libwebp`), and a few ImageMagick calls with fonts or PDFs in bomcad and the home soda machine.

**Which one a command is.** `ffmpeg -hide_banner -filters | grep drawtext` prints nothing on the slim build. `readlink /opt/homebrew/bin/ffmpeg` shows which keg the command points at.

**Switching the commands over** is `brew unlink ffmpeg imagemagick`, then `brew link --force ffmpeg-full imagemagick-full`. As of 02:40 this has not been run: it changes what every project's `ffmpeg` and `magick` are, so it waits on Derek's word. A dry run of the link showed no conflicts beyond the slim builds' own files.

The install itself was `HOMEBREW_NO_AUTO_UPDATE=1 HOMEBREW_NO_AUTOREMOVE=1 HOMEBREW_NO_INSTALL_CLEANUP=1 HOMEBREW_NO_INSTALLED_DEPENDENTS_CHECK=1 brew install ffmpeg-full imagemagick-full`. It brought `llama.cpp`, `whisper.cpp` and `ghostscript` among its 57 formulae and upgraded `gnutls`, `nettle`, `p11-kit`, `libtasn1` and `librsvg`.

**Rules that would have prevented this**

- `brew uninstall` runs autoremove by default. Set `HOMEBREW_NO_AUTOREMOVE=1` and remove dependencies by name.
- `brew install` upgrades the dependencies it shares with what is already installed. Run `brew install --dry-run <formula>` and read the "Would upgrade" list before installing anything with a deep tree.

Related: [[homebrew-python-default-takeover]], [[video-venv]], [[voice-narration]].
