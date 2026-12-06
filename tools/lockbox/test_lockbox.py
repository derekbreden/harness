#!/usr/bin/python3 -I
"""End-to-end lockbox checks against a throwaway service prefix in the login keychain."""
import json
import os
import pty
import select
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

LOCKBOX = os.environ.get("LOCKBOX_BIN") or str(Path(__file__).resolve().parent / "lockbox")
INDEX_FIELDS = {"env", "description", "file_mirror", "updated_at"}


def run(args, env, stdin_data=None, check=True):
    return subprocess.run([LOCKBOX, *args], input=stdin_data, text=True, capture_output=True, env=env, check=check)


def prompts_shown(prefix, since):
    """Keychain dialogs macOS displayed for this run's items; lockbox is expected to cause none."""
    shown = subprocess.run(
        ["/usr/bin/log", "show", "--start", since, "--style", "compact", "--predicate",
         'process == "securityd" AND eventMessage CONTAINS "displaying keychain prompt"'],
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    return [line for line in shown.splitlines() if prefix in line]


def in_terminal(command, typed, env, wait=20):
    """Runs a shell command on a pseudo-terminal, types `typed` at lockbox's prompt, and returns (screen text, exit code)."""
    pid, fd = pty.fork()
    if pid == 0:
        os.execve("/bin/sh", ["/bin/sh", "-c", command], env)
    screen = b""
    sent = False
    status = None
    deadline = time.time() + wait
    while time.time() < deadline:
        readable, _, _ = select.select([fd], [], [], 0.2)
        if readable:
            try:
                data = os.read(fd, 65536)
            except OSError:
                break
            if not data:
                break
            screen += data
            if not sent and b"press Enter" in screen:
                time.sleep(0.2)
                for start in range(0, len(typed), 256):
                    os.write(fd, typed[start:start + 256])
                sent = True
        else:
            done, status = os.waitpid(pid, os.WNOHANG)
            if done:
                break
            status = None
    if status is None:
        try:
            done, status = os.waitpid(pid, os.WNOHANG)
            if not done:
                os.kill(pid, 9)
                _, status = os.waitpid(pid, 0)
        except ChildProcessError:
            status = 0
    try:
        os.close(fd)
    except OSError:
        pass
    code = os.WEXITSTATUS(status) if os.WIFEXITED(status) else -1
    return screen.decode("utf-8", "replace"), code


def main():
    with tempfile.TemporaryDirectory(prefix="lockbox-test-") as tmp:
        tmp_p = Path(tmp)
        prefix = f"dev.derekbreden.lockbox.test.{os.getpid()}:"
        env = os.environ.copy()
        env["LOCKBOX_SERVICE_PREFIX"] = prefix
        env["LOCKBOX_INDEX"] = str(tmp_p / "index.json")
        env["LOCKBOX_SECURITY_TIMEOUT"] = "8"
        started = time.strftime("%Y-%m-%d %H:%M:%S")
        idx_p = Path(env["LOCKBOX_INDEX"])
        used = set()

        def has(name):
            return run(["has", name], env, check=False).returncode == 0

        def get(name):
            return run(["get", name], env).stdout

        try:
            # Printable values with shell-hostile characters store, read back and stay out of every output.
            secret1 = 'sk-test_"quoted" $var \\slash 12345'
            used.add("elevenlabs")
            r = run(["set", "elevenlabs"], env, stdin_data=secret1 + "\n")
            assert secret1 not in r.stdout + r.stderr
            assert "ELEVENLABS_API_KEY" in r.stdout
            assert str(len(secret1)) not in r.stdout, "a piped `set` reports no length"
            assert has("elevenlabs") and not has("nonexistent")
            assert get("elevenlabs") == secret1
            listing = run(["list"], env).stdout
            assert "elevenlabs" in listing and "OK" in listing and secret1 not in listing

            # The index holds names, env vars, file copies and dates, and nothing derived from a value.
            assert stat.S_IMODE(idx_p.stat().st_mode) == 0o600
            index = json.loads(idx_p.read_text(encoding="utf-8"))
            assert secret1 not in idx_p.read_text(encoding="utf-8")
            assert all(set(meta) <= INDEX_FIELDS for meta in index["keys"].values()), index

            # `run` puts the value in the child's environment under the default and an explicit name.
            r = run(
                ["run", "-e", "elevenlabs", "-e", "CUSTOM_KEY=elevenlabs", "--", sys.executable, "-c",
                 "import os; print(os.environ['ELEVENLABS_API_KEY'] == os.environ['CUSTOM_KEY'], len(os.environ['ELEVENLABS_API_KEY']))"],
                env,
            )
            assert r.stdout.strip() == f"True {len(secret1)}"

            # `import --strip-env --delete` unwraps an assignment and removes the source file.
            plain = tmp_p / "legacy_key.txt"
            plain.write_text('export GEMINI_API_KEY="AIza-test-999"\n', encoding="utf-8")
            used.add("gemini")
            run(["import", "gemini", str(plain), "--strip-env", "--delete"], env)
            assert not plain.exists()
            assert get("gemini") == "AIza-test-999"

            # `import --mirror` keeps a chmod 600 file copy, and `set` keeps that copy in step.
            mir = tmp_p / "opencode_mirror_key"
            mir.write_text("sk-ant-initial-001\n", encoding="utf-8")
            os.chmod(mir, 0o644)
            used.add("anthropic")
            run(["import", "anthropic", str(mir), "--mirror"], env)
            assert stat.S_IMODE(mir.stat().st_mode) == 0o600
            assert get("anthropic") == "sk-ant-initial-001"
            run(["set", "anthropic"], env, stdin_data="sk-ant-rotated-002\n")
            assert get("anthropic") == "sk-ant-rotated-002"
            assert mir.read_text(encoding="utf-8").strip() == "sk-ant-rotated-002"
            assert stat.S_IMODE(mir.stat().st_mode) == 0o600

            # `--delete` with `--mirror` is refused before anything is stored.
            both = tmp_p / "both.txt"
            both.write_text("value-for-both\n", encoding="utf-8")
            used.add("both")
            assert run(["import", "both", str(both), "--delete", "--mirror"], env, check=False).returncode != 0
            assert both.exists() and not has("both")

            # Line breaks, non-ASCII text, hex-looking text and the storage marker itself all read back exactly.
            for name, value in (
                ("pem", "-----BEGIN PRIVATE KEY-----\nQUJDREVGRw==\n-----END PRIVATE KEY-----"),
                ("unicode", "pässwörd-ключ-鍵"),
                ("hexy", "deadbeefcafe0123456789abcdef0a0d"),
                ("marked", "lockbox-b64:not-really-base64"),
            ):
                used.add(name)
                run(["set", name], env, stdin_data=value + "\n")
                assert get(name) == value, name

            # A value past the keychain tool's line limit is refused, leaks nothing, and leaves the old value in place.
            too_long = "N" + "0123456789abcdef" * 150
            used.add("rot")
            run(["set", "rot"], env, stdin_data="old-value-123\n")
            r = run(["set", "rot"], env, stdin_data=too_long + "\n", check=False)
            assert r.returncode != 0 and "too long" in r.stderr
            assert too_long[:40] not in r.stdout + r.stderr
            assert too_long.encode().hex()[-80:] not in r.stdout + r.stderr
            assert get("rot") == "old-value-123"
            used.add("fresh")
            assert run(["set", "fresh"], env, stdin_data=too_long + "\n", check=False).returncode != 0
            assert not has("fresh")
            near_limit = "L" * 1800
            run(["set", "rot"], env, stdin_data=near_limit + "\n")
            assert get("rot") == near_limit

            # The hidden prompt takes short and 1,500-character pastes, shows no value, and reports the length typed.
            for name, value in (("typed51", "K" + "a1B2c3D4e5" * 5), ("typed1500", ("T" + "0123456789abcde" * 100)[:1500])):
                used.add(name)
                screen, code = in_terminal(f'"{LOCKBOX}" set {name}', (value + "\n").encode(), env)
                assert code == 0, (name, code, screen[-200:].replace(value, "<value>"))
                assert value[:30] not in screen
                assert f"{len(value)} characters" in screen
                assert get(name) == value

            # A second pasted line is dropped; it does not reach the next program reading the terminal.
            used.add("twolines")
            screen, code = in_terminal(
                f'"{LOCKBOX}" set twolines; IFS= read -r -t 2 leftover; echo "LEFTOVER=[$leftover]"',
                b"first-line-value-0001\necho second-line-0002\n",
                env,
            )
            assert get("twolines") == "first-line-value-0001"
            assert "LEFTOVER=[]" in screen, screen[-200:]

            # Ctrl-C at the prompt, or an arrow key in the paste, stores nothing.
            used.add("cancelled")
            screen, code = in_terminal(f'"{LOCKBOX}" set cancelled', b"partial-value\x03", env)
            assert code == 130 and not has("cancelled"), (code, screen[-200:])
            used.add("arrowkey")
            screen, code = in_terminal(f'"{LOCKBOX}" set arrowkey', b"abc\x1b[Ddef\n", env)
            assert code != 0 and not has("arrowkey"), (code, screen[-200:])

            # `doctor` strips fingerprint and length fields an earlier version wrote, and prints no value.
            index = json.loads(idx_p.read_text(encoding="utf-8"))
            index["keys"]["elevenlabs"].update({"sha256_prefix": "0badf00d", "length": 34})
            idx_p.write_text(json.dumps(index), encoding="utf-8")
            os.chmod(idx_p, 0o600)
            doctor = run(["doctor"], env, check=False)
            assert secret1 not in doctor.stdout + doctor.stderr
            index = json.loads(idx_p.read_text(encoding="utf-8"))
            assert all(set(meta) <= INDEX_FIELDS for meta in index["keys"].values()), index

            for name in ("elevenlabs", "gemini", "anthropic"):
                run(["rm", name], env)
                assert not has(name)

            # Nothing above made macOS put a keychain dialog on screen.
            time.sleep(1)
            assert not prompts_shown(prefix, started), "a lockbox command raised a keychain dialog"

            print("ALL LOCKBOX TESTS PASSED")
        finally:
            for name in used:
                subprocess.run(
                    ["/usr/bin/security", "delete-generic-password", "-s", prefix + name],
                    capture_output=True,
                    check=False,
                )


if __name__ == "__main__":
    main()
