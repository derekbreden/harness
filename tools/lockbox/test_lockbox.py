#!/usr/bin/env python3
"""End-to-end tests for lockbox against an isolated macOS Login Keychain namespace."""
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

LOCKBOX = str(Path(__file__).resolve().parent / "lockbox")


def run(args, env, stdin_data=None, check=True):
    return subprocess.run(
        [sys.executable, LOCKBOX, *args],
        input=stdin_data,
        text=True,
        capture_output=True,
        env=env,
        check=check,
    )


def main():
    with tempfile.TemporaryDirectory(prefix="lockbox-test-") as tmp:
        tmp_p = Path(tmp)
        env = os.environ.copy()
        env["LOCKBOX_SERVICE_PREFIX"] = f"dev.derekbreden.lockbox.test.{os.getpid()}:"
        env["LOCKBOX_INDEX"] = str(tmp_p / "index.json")

        created_names = []
        try:
            # 1. set + get + has (tricky characters: quotes, spaces, $, \)
            secret1 = 'sk-test_"quoted" $var \\slash 12345'
            r = run(["set", "elevenlabs"], env, stdin_data=secret1 + "\n")
            created_names.append("elevenlabs")
            assert secret1 not in r.stdout, "set leaked secret to stdout!"
            assert "ELEVENLABS_API_KEY" in r.stdout

            assert run(["has", "elevenlabs"], env).returncode == 0
            assert run(["has", "nonexistent"], env, check=False).returncode == 1
            assert run(["get", "elevenlabs"], env).stdout == secret1

            # 2. list never prints secret value
            r_ls = run(["list"], env)
            assert "elevenlabs" in r_ls.stdout
            assert "OK" in r_ls.stdout
            assert secret1 not in r_ls.stdout, "list leaked secret!"

            # 3. index.json is chmod 600 and has zero secret bytes
            idx_p = Path(env["LOCKBOX_INDEX"])
            assert stat.S_IMODE(idx_p.stat().st_mode) == 0o600
            assert secret1 not in idx_p.read_text(encoding="utf-8")

            # 4. run injects env vars cleanly (default & explicit mapping)
            r_run = run(
                ["run", "-e", "elevenlabs", "-e", "CUSTOM_KEY=elevenlabs", "--",
                 sys.executable, "-c", "import os; print(os.environ['ELEVENLABS_API_KEY'] == os.environ['CUSTOM_KEY'], len(os.environ['ELEVENLABS_API_KEY']))"],
                env,
            )
            assert r_run.stdout.strip() == f"True {len(secret1)}"

            # 5. import --strip-env --delete verifies & deletes plaintext source
            plain = tmp_p / "legacy_key.txt"
            plain.write_text('export GEMINI_API_KEY="AIza-test-999"\n', encoding="utf-8")
            run(["import", "gemini", str(plain), "--strip-env", "--delete"], env)
            created_names.append("gemini")
            assert not plain.exists(), "--delete should remove source file"
            assert run(["get", "gemini"], env).stdout == "AIza-test-999"

            # 6. import --mirror keeps chmod 600 mirror & `set` keeps it synced
            mir = tmp_p / "opencode_mirror_key"
            mir.write_text("sk-ant-initial-001\n", encoding="utf-8")
            os.chmod(mir, 0o644)
            run(["import", "anthropic", str(mir), "--mirror"], env)
            created_names.append("anthropic")
            assert stat.S_IMODE(mir.stat().st_mode) == 0o600
            assert run(["get", "anthropic"], env).stdout == "sk-ant-initial-001"

            # Rotate via `set` and verify mirror updates automatically!
            run(["set", "anthropic"], env, stdin_data="sk-ant-rotated-002\n")
            assert run(["get", "anthropic"], env).stdout == "sk-ant-rotated-002"
            assert mir.read_text(encoding="utf-8").strip() == "sk-ant-rotated-002"
            assert stat.S_IMODE(mir.stat().st_mode) == 0o600

            # 7. rm cleans up cleanly
            for n in list(created_names):
                run(["rm", n], env)
                created_names.remove(n)
                assert run(["has", n], env, check=False).returncode == 1

            print("ALL LOCKBOX TESTS PASSED!")
        finally:
            for n in created_names:
                run(["rm", n], env, check=False)


if __name__ == "__main__":
    main()
