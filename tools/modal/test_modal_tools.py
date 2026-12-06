"""Unit tests for the shared harness modal and modal-python shell wrappers."""
from __future__ import annotations

import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent


def make_exec(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


class ModalWrapperTests(unittest.TestCase):
    def test_uses_lockbox_when_env_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            venv = root / "venv"
            make_exec(venv / "bin" / "modal", "#!/usr/bin/env bash\nprintf 'BIN:%s\\n' \"$*\"\n")
            make_exec(venv / "bin" / "python", "#!/usr/bin/env bash\nprintf 'PY:%s\\n' \"$*\"\n")
            lockbox = make_exec(
                root / "lockbox",
                "#!/usr/bin/env bash\nprintf 'LOCKBOX:%s\\n' \"$*\"\n",
            )
            env = {
                "PATH": os.environ["PATH"],
                "HOME": str(root),
                "HARNESS_MODAL_VENV": str(venv),
                "HARNESS_LOCKBOX_BIN": str(lockbox),
            }
            for wrapper, target_name in (("modal", "modal"), ("modal-python", "python")):
                res = subprocess.run(
                    [str(TOOLS_DIR / wrapper), "app", "list"],
                    env=env,
                    capture_output=True,
                    text=True,
                    check=True,
                )
                expected = (
                    f"LOCKBOX:run -e MODAL_TOKEN_ID=modal-token-id "
                    f"-e MODAL_TOKEN_SECRET=modal -- {venv}/bin/{target_name} app list\n"
                )
                self.assertEqual(res.stdout, expected)

    def test_bypasses_lockbox_when_env_already_present(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            venv = root / "venv"
            make_exec(venv / "bin" / "modal", "#!/usr/bin/env bash\nprintf 'DIRECT:%s\\n' \"$*\"\n")
            env = {
                "PATH": os.environ["PATH"],
                "HOME": str(root),
                "HARNESS_MODAL_VENV": str(venv),
                "HARNESS_LOCKBOX_BIN": str(root / "missing-lockbox"),
                "MODAL_TOKEN_ID": "test-id",
                "MODAL_TOKEN_SECRET": "test-secret",
            }
            res = subprocess.run(
                [str(TOOLS_DIR / "modal"), "--version"],
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(res.stdout, "DIRECT:--version\n")

    def test_fails_cleanly_when_venv_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "PATH": os.environ["PATH"],
                "HOME": tmp,
                "HARNESS_MODAL_VENV": f"{tmp}/does-not-exist",
            }
            res = subprocess.run(
                [str(TOOLS_DIR / "modal"), "app", "list"],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 127)
            self.assertIn("missing venv binary", res.stderr)

    def test_modal_whisper_wrapper_invokes_modal_python_with_script(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            venv = root / "venv"
            make_exec(venv / "bin" / "python", "#!/usr/bin/env bash\nprintf 'PY:%s\\n' \"$*\"\n")
            env = {
                "PATH": os.environ["PATH"],
                "HOME": str(root),
                "HARNESS_MODAL_VENV": str(venv),
                "MODAL_TOKEN_ID": "test-id",
                "MODAL_TOKEN_SECRET": "test-secret",
            }
            res = subprocess.run(
                [str(TOOLS_DIR / "modal-whisper"), "deploy"],
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(res.stdout, f"PY:{TOOLS_DIR / 'modal_whisper.py'} deploy\n")


if __name__ == "__main__":
    unittest.main()
