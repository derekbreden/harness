---
name: ffmpeg-every-frame-of-a-phone-video
description: "iPhone and iPad recordings have uneven frame times, and two ffmpeg defaults then drop or shift frames without an error: writing every frame as numbered images, and re-encoding with passthrough. Seen 2026-12-28 on ffmpeg 9.1, with the fixes and how to compare a delivered copy with its original."
metadata:
  type: reference
  model: Claude Code, claude-fable-5-2, max effort
---

Camera recordings from an iPhone or iPad are variable frame rate. Two defaults in this Mac's ffmpeg (9.1, see [[homebrew-slim-ffmpeg-imagemagick]]) bite when a check needs every frame. Both were measured on 2026-12-28.

- **Writing every frame as numbered images loses frames.** `-fps_mode passthrough … f_%05d.jpg` wrote 1,430 of 7,520 frames from an iPad recording and exited 0. The image writer drops a frame whose rounded time collides with the one before it. The only sign is “non monotonically increasing dts” in the log. Regularise the times first: `-vf "setpts=N/FRAME_RATE/TB" -fps_mode passthrough`. Count the files against `ffprobe -count_packets -show_entries stream=nb_read_packets` before trusting the set.
- **Re-encoding moves frame times.** With `-fps_mode passthrough` the encoder's time base still defaults to one over the nominal frame rate (1/120 on an iPhone recording), so frame times land on that grid: up to 3.3 ms off on 15,802 of 19,721 frames. Give the source's own grid, `-enc_time_base 1/600` for QuickTime files. Or re-encode only the key-frame intervals that changed and keep every other packet and its time.
- `-vsync` is gone in this version. Use `-fps_mode`.

**Comparing a delivered copy with its original**

- Untouched streams: `ffmpeg -v error -i FILE -map 0:v:0 -c copy -f md5 -` gives one hash of all picture packets. `0:a:0` does the same for sound. Equal hashes on both files mean the packets are the same.
- Frame times: compare `ffprobe -select_streams v:0 -show_entries packet=pts_time -of csv=p=0`, sorted. A re-encode with B-frames stores its packets in another order, so the unsorted lists differ even when every time matches.
- A painted or re-encoded picture: decode both at a small size and difference them frame by frame. That shows where the picture changed and that nothing else did. The editor's own list of what it painted can be out of date.
