---
name: homebrew-slim-ffmpeg-imagemagick
description: "Homebrew's ffmpeg and imagemagick are now slim builds; the complete ones are the keg-only ffmpeg-full and imagemagick-full. Since 2026-12-17 this Mac has the slim ffmpeg 9.1 (no drawtext, subtitles, zscale, soxr, libwebp, vidstab) and slim ImageMagick (no PDF, EXR, RAW, JPEG XL); brew uninstall autoremoves dependencies unless HOMEBREW_NO_AUTOREMOVE=1"
metadata:
  type: reference
  model: Claude Code, claude-fable-5-2, max effort
---

Homebrew split two formulae. `ffmpeg` and `imagemagick` are slim builds; `ffmpeg-full` and `imagemagick-full` carry what the old ones had, and both are keg-only, so they are not on `PATH` until linked.

**This Mac, as of 2026-12-17 02:20.** Before that night it had ffmpeg 7.1.1 and ImageMagick 7.1.1-47, both complete. A `brew install synfig` from a Claude Code subagent upgraded them to the slim 9.1 and 7.1.2-38 (see [[homebrew-python-default-takeover]]). Removing Synfig afterwards with `brew uninstall` also removed, by Homebrew's automatic autoremove, every library only the old ffmpeg and ImageMagick had needed (libass, zimg, libsoxr, rubberband, libvidstab, tesseract, leptonica, openexr, libomp, theora, speex, xvid and more). The complete builds are **not installed**: an agent's attempt to install them was not allowed to run, and the choice was left with Derek.

**What the slim builds lack**

- `ffmpeg` 9.1 is built with `libx264 libx265 libvpx libsvtav1 libdav1d libopus libmp3lame libvmaf videotoolbox audiotoolbox` and nothing else. Missing: the `drawtext`, `subtitles`, `zscale` and `vidstab` filters, the `soxr` resampler, and the `libwebp` encoder. The native encoders and filters still work (`aac`, `gif`, `palettegen`, `loudnorm`, `ebur128`, `xfade`, `overlay`, `scale`).
- `magick` has `bzlib freetype heic jng jpeg lcms ltdl lzma png tiff webp xml zlib zstd`. Missing: fontconfig (fonts by name), Ghostscript (PDF and PostScript), OpenEXR, RAW, JPEG 2000, JPEG XL.
- The `tesseract` command is gone.

**Who uses the missing parts** (a grep of tracked files, not a run): `audio-post` in this repo (`resampler=soxr`), the home soda machine's marketing video (`drawtext`, `subtitles=`, `zscale`), Short Big Words (`libwebp`), and a few ImageMagick calls with fonts or PDFs in bomcad and the home soda machine.

**Putting them back.** Check first with `ffmpeg -hide_banner -filters | grep drawtext`. If it prints nothing:

```sh
HOMEBREW_NO_AUTO_UPDATE=1 HOMEBREW_NO_AUTOREMOVE=1 HOMEBREW_NO_INSTALL_CLEANUP=1 brew install ffmpeg-full imagemagick-full
```

On 2026-12-17 a dry run of that listed 44 formulae for `ffmpeg-full` (among them `llama.cpp` and `whisper.cpp`) with 4 upgrades (`gnutls`, `nettle`, `p11-kit`, `libtasn1`), and 19 for `imagemagick-full` (among them `ghostscript`) with `librsvg` upgraded, and no Python. The keg-only builds then have to replace the slim ones on `PATH` (`brew unlink ffmpeg imagemagick`, then `brew link --force ffmpeg-full imagemagick-full`; not run here, so check `ffmpeg -buildconf` afterwards).

**Rules that would have prevented this**

- `brew uninstall` runs autoremove by default. Set `HOMEBREW_NO_AUTOREMOVE=1` and remove dependencies by name.
- `brew install` upgrades the dependencies it shares with what is already installed. Run `brew install --dry-run <formula>` and read the "Would upgrade" list before installing anything with a deep tree.

Related: [[homebrew-python-default-takeover]], [[video-venv]], [[voice-narration]].
