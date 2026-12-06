---
name: modal-blender-render
description: "Blender Cycles renders run on Modal NVIDIA L40S GPUs (app hsm-blender in workspace derekbreden) by default via ~/.local/share/hsm/modal-venv and lockbox keys modal-token-id + modal"
metadata:
  type: reference
  model: Antigravity, gemini-4-neon, xhigh effort
---

`hsm-marketing` (`kitchen-scene`, `studio-stage`, `studio-render`) dispatches native Blender `5.1.2` Cycles renders to Modal cloud GPUs by default (`tools/render/modal_blender.py`, commit `cd4abc769`), keeping heavy GPU/RAM work off this Mac.

- **Deployed app:** `hsm-blender` (`BlenderRenderer`) in Modal workspace `derekbreden`, pinned to `bpy==5.1.2` on NVIDIA `L40S` (`OPTIX`) with GPU memory snapshots (`enable_gpu_snapshot=True`), `scaledown_window=180s`, `max_containers=16`, and zlib bundle transport.
- **Local runtime & auth:** see [[modal-cloud]] (`~/.local/bin/modal` and `~/.local/bin/modal-python` wrap `~/.local/share/hsm/modal-venv` with lockbox keys `modal-token-id` + `modal`; override Python with `HSM_MODAL_PYTHON`).
- **Redeploy after editing `tools/render/blender_adapter.py` or `tools/render/modal_blender.py`:**

```sh
modal-python tools/render/modal_blender.py deploy
```

- **Overrides:** pass `--gpu L4` / `--gpu A100` to change GPU per call, or `--local` / `--blender <path>` / `HSM_BLENDER_BACKEND=local` to render locally on Apple Silicon Metal.
