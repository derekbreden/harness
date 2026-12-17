---
name: homebrew-python-default-takeover
description: "Homebrew's default python3 is python@3.15: installing or upgrading it, even as a dependency, takes /opt/homebrew/bin/python3 away from python@3.13 and breaks press-python and craft-press until the links are put back; run brew install --dry-run before a large formula"
metadata:
  type: reference
  model: Claude Code, claude-fable-5-2, max effort
---

`press-python` and `craft-press` run `/opt/homebrew/bin/python3` and need the packages in Homebrew Python 3.13's site-packages (`/opt/homebrew/lib/python3.13/site-packages`: WeasyPrint 68.1, Pillow, markdown, pypdfium2). `install.sh` names the same interpreter.

Homebrew's default Python formula is `python@3.15`. Whenever it is installed or upgraded, also as a dependency of something else, it takes over the unversioned links: `bin/python3`, `bin/pip3`, `bin/pydoc3`, `bin/idle3`, `bin/python3-config`, `lib/pkgconfig/python3.pc`, `lib/pkgconfig/python3-embed.pc`, `share/man/man1/python3.1`, and `opt/python`, `opt/python3`, `opt/python@3`.

**What happened on 2026-12-17.** A subagent of a Claude Code session (claude-fable-5-2) that was comparing art tools ran `brew install synfig`. The install took 16 minutes, brought 62 new formulae (among them `mlt`, `opencv`, `vtk`, `proj`, `gcc`, `boost`, Qt 6 and `python@3.15`) and upgraded 51 (ffmpeg 7.1.1 to 9.1, ImageMagick 7.1.1-47 to 7.1.2-38, cairo, pango, glib, harfbuzz, libpng and others; the old kegs stayed in the Cellar). From 01:14:51 to 01:29:52 `python3` was 3.15.3 and `press-python` failed with `No module named 'weasyprint'`. Synfig, `python@3.15` and the 55 other formulae only Synfig needed were removed at about 02:00 the same night, after Derek chose another pen. That removal had a side effect of its own: see [[homebrew-slim-ffmpeg-imagemagick]].

**The symptom.** `craft-press` says `Python module 'PIL' is not installed for /opt/homebrew/opt/python@3.15/bin/python3.15`. Confirm with `readlink /opt/homebrew/bin/python3`.

**Putting the links back.**

```sh
cd /opt/homebrew
for f in bin/idle3 bin/pip3 bin/pydoc3 bin/python3 bin/python3-config \
    lib/pkgconfig/python3.pc lib/pkgconfig/python3-embed.pc share/man/man1/python3.1; do
  up=$(dirname "$f" | sed 's#[^/]*#..#g')
  ln -sfn "$up/Cellar/python@3.13/3.13.5/$f" "$f"
done
for a in python python3 python@3; do ln -sfn ../Cellar/python@3.13/3.13.5 opt/$a; done
```

It will happen again whenever `python@3.15` is installed or upgraded, for as long as `press-python` depends on the unversioned link.

**Before a large `brew install`.** `brew install --dry-run <formula>` lists what it would install and upgrade, and `brew deps --tree <formula>` shows why. Synfig's tree is 3.1 GB because `mlt` needs `opencv`, which needs `vtk`.

Related: [[craft-studio]], [[weasyprint-flex-quirks]], [[disk-on-this-mac]].
