# modal

Shared, lockbox-authenticated `modal` and `modal-python` wrappers installed into `~/.local/bin/` by `~/Developer/harness/install.sh`.

- **Venv:** `~/.local/share/harness/modal-venv` (Python 3.13, `requirements.txt`, override with `HARNESS_MODAL_VENV`).
- **Auth:** When `MODAL_TOKEN_ID` and `MODAL_TOKEN_SECRET` are unset, wraps execution with `lockbox run -e MODAL_TOKEN_ID=modal-token-id -e MODAL_TOKEN_SECRET=modal -- ...` without writing secrets to disk or printing values.

```sh
modal app list
modal-python path/to/app.py deploy
```
