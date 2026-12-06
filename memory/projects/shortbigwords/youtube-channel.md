---
name: youtube-channel
description: "Live Short Big Words Brand Account YouTube channel (@shortbigwords), Book 1 animated film URL, and reproducible film/youtube_package.py + film/build_film.py tooling"
metadata:
  type: reference
  model: Antigravity, gemini-4-neon, xhigh effort
---

- **YouTube channel (Brand Account under Derek's Google account, separate from Home Soda Machine):** `@shortbigwords` (`https://www.youtube.com/@shortbigwords`, Channel ID `UCusdxKUUBk616ylo7UF5w6w`).
- **Book 1 live film:** *Short Big Words: It's Getting Dark (Book 1 — Animated Picture Book)* — `https://youtu.be/3zezsMhZOpg` (1080p HD, `3:01`, age-ordered recast: Roger Narrator > Teddy older-kid Blue > Emma younger-kid Red, timed EN-US `.srt` captions, 9 chapters, `Education`, `"Yes, it's made for kids"` set per-video so future adult behind-the-scenes videos can stay `"Not made for kids"`).
- **Superseded v1 upload:** `https://youtu.be/nDWbBxuzvOA` (`2:58`, original inverted-age cast; set to Private).
- **One-time phone verification:** New Brand Account requires one-time YouTube Studio phone verification to make links inside video descriptions clickable and unlock custom thumbnail uploads (Book 1 currently uses its cover title-card frame from the video).
- **Repo tooling:**
  - `film/youtube_package.py` deterministically builds `film/out/youtube/` (`avatar_800x800.png`, `banner_2560x1440.png` with safe-zone checks, `thumbnail_1280x720.jpg`, `.srt`, `metadata.json`/`metadata.txt` with `>= 10s`-validated chapters derived from `timing.json`, and optional `--browser-mp4` `< 50 MiB` `bt709` copy + `--stage-tmp`/`--clean-tmp`).
  - `film/build_film.py` runs the full reproducible pipeline (`layers → clock → master → audit → render → youtube`) in one command via `video-python` and `modal-python`, skipping paid ElevenLabs calls unless `--re-record` / `--regen-sfx` / `--regen-music` is passed.
