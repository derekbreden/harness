"""Live delivery through the installed desktop runtimes.

Codex desktop IPC uses length-prefixed JSON requests. Claude's registered peer
socket accepts authenticated newline-delimited JSON. OpenCode sessions accept
`session.prompt` requests through the running background service via
`opencode-cli` without spawning a second core. A timeout after submission is
uncertain, never a reason to resend through another transport.
"""

import hashlib
import json
import os
import re
import shutil
import socket
import stat
import struct
import subprocess
import sys
import time
import uuid


PEER_MODES = ("bypass", "prompting")


class DeliveryError(Exception):
    def __init__(self, message, *, uncertain=False):
        super().__init__(message)
        self.uncertain = uncertain


def _owned_path(path, kind):
    info = os.lstat(path)
    valid = stat.S_ISSOCK(info.st_mode) if kind == "socket" else stat.S_ISREG(info.st_mode)
    if not valid or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise DeliveryError(f"{kind} is not a same-user protected {kind}: {path}")


def _verify_peer(sock, expected_pid):
    if sys.platform == "darwin":
        # macOS sys/un.h: SOL_LOCAL = 0, LOCAL_PEERPID = 2.
        pid = sock.getsockopt(0, 2)
    elif sys.platform.startswith("linux"):
        pid, uid, _ = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        if uid != os.getuid():
            raise DeliveryError("connected peer is owned by another user")
    else:
        raise DeliveryError("cannot verify the local peer on this platform")
    if pid != expected_pid:
        raise DeliveryError("connected peer is not the process in the session registry")


class CodexIPC:
    """A client of the existing desktop router; does not start another core."""

    def __init__(self, path, timeout=30):
        self.path = path
        self.timeout = timeout
        self.client_id = "initializing-client"
        self.sock = None

    def __enter__(self):
        _owned_path(self.path, "socket")
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            self.sock.settimeout(self.timeout)
            self.sock.connect(self.path)
            result = self.request("initialize", {"clientType": "relay"}, version=0)
            self.client_id = result["result"]["clientId"]
            return self
        except Exception:
            self.sock.close()
            raise

    def __exit__(self, *args):
        self.sock.close()

    def _write(self, packet):
        data = json.dumps(packet, ensure_ascii=False).encode("utf-8")
        self.sock.sendall(struct.pack("<I", len(data)) + data)

    def _read_exact(self, count, deadline):
        data = bytearray()
        while len(data) < count:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("desktop IPC response timed out")
            self.sock.settimeout(remaining)
            chunk = self.sock.recv(count - len(data))
            if not chunk:
                raise EOFError("desktop IPC connection closed")
            data.extend(chunk)
        return data

    def request(self, method, params, *, version, target=None, mutating=False):
        rid = str(uuid.uuid4())
        packet = {"type": "request", "requestId": rid,
                  "sourceClientId": self.client_id, "version": version,
                  "method": method, "params": params,
                  "timeoutMs": int(self.timeout * 1000)}
        if target:
            packet["targetClientId"] = target
        deadline = time.monotonic() + self.timeout
        try:
            self.sock.settimeout(self.timeout)
            self._write(packet)
            while True:
                size, = struct.unpack("<I", self._read_exact(4, deadline))
                if not 0 < size <= 16 * 1024 * 1024:
                    raise ValueError("invalid desktop IPC frame length")
                reply = json.loads(self._read_exact(size, deadline))
                if reply.get("type") == "client-discovery-request":
                    self._write({"type": "client-discovery-response",
                                 "requestId": reply["requestId"],
                                 "response": {"canHandle": False}})
                    continue
                if reply.get("type") != "response" or reply.get("requestId") != rid:
                    continue
                if reply.get("resultType") == "error":
                    detail = reply.get("error", "desktop rejected request")
                    # A router timeout/disconnection can occur after the owner
                    # accepted the request. Never fall back after this result.
                    uncertain = mutating and any(word in detail.lower() for word in
                        ("timeout", "timed out", "disconnected", "outcome-unknown"))
                    raise DeliveryError(detail, uncertain=uncertain)
                if reply.get("resultType") != "success" or reply.get("method") != method:
                    raise ValueError("unexpected desktop IPC response")
                return reply
        except DeliveryError:
            raise
        except (OSError, EOFError, ValueError, KeyError) as exc:
            raise DeliveryError(f"{method}: {exc}", uncertain=mutating) from exc


def send_codex(thread_id, text, codex_home, *, timeout=30):
    """Steer an active task; start a turn only after an explicit idle rejection."""
    message_id = str(uuid.uuid4())
    content = [{"type": "text", "text": text, "text_elements": []}]
    submitted = False
    try:
        with CodexIPC(os.path.join(codex_home, "ipc", "ipc.sock"), timeout) as ipc:
            owner = ipc.request("thread-owner-discovery",
                                {"hostId": "local", "conversationId": thread_id},
                                version=1)["handledByClientId"]
            restore = {"id": message_id, "text": text, "createdAt": int(time.time() * 1000),
                       "context": {"prompt": text, "addedFiles": [], "fileAttachments": [],
                                   "ideContext": None, "imageAttachments": []}}
            try:
                submitted = True
                response = ipc.request("thread-follower-steer-turn",
                    {"conversationId": thread_id, "clientUserMessageId": message_id,
                     "input": content, "restoreMessage": restore, "attachments": []},
                    version=1, target=owner, mutating=True)
                result = response["result"]["result"]
                if not result.get("turnId"):
                    raise DeliveryError("steering response omitted turnId", uncertain=True)
                return {"status": "steered", "turnId": result["turnId"], "messageId": message_id}
            except DeliveryError as exc:
                if exc.uncertain or str(exc) != (
                        f"Cannot steer conversation {thread_id} because its active turn already ended"):
                    raise
            # The owner confirmed that steering added nothing. Inherit the
            # task's saved model, permissions, working directory, and settings.
            response = ipc.request("thread-follower-start-turn",
                {"conversationId": thread_id,
                 "turnStart": {"request": {"threadId": thread_id, "input": content,
                                            "clientUserMessageId": message_id},
                               "context": {"inheritThreadSettings": True}}},
                version=2, target=owner, mutating=True)
            result = response["result"]["result"]
            turn_id = result.get("turn", {}).get("id")
            if not turn_id:
                raise DeliveryError("turn start response omitted turn id", uncertain=True)
            return {"status": "started", "turnId": turn_id, "messageId": message_id}
    except DeliveryError:
        raise
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise DeliveryError(f"Codex desktop delivery failed: {exc}", uncertain=submitted) from exc


def _claude_auth(peer, sessions_root):
    digest = hashlib.sha256(os.path.abspath(peer["socket"]).encode()).hexdigest()
    path = os.path.join(sessions_root, f"{peer['pid']}.{digest}.key")
    _owned_path(path, "file")
    with open(path) as stream:
        token = json.load(stream).get("peerToken")
    if not isinstance(token, str) or not re.fullmatch(r"[0-9a-fA-F]{32}", token):
        raise DeliveryError("Claude peer authentication key is invalid")
    return {"type": "auth", "token": token}


def send_claude(peer, text, sender, sessions_root, *, mode="bypass", timeout=5):
    """Submit to the native peer receiver, whose enqueue callback wakes Claude.

    The receiver records the connecting process as the peer. `from-name` is a
    display label; no Claude process address or verified identity is impersonated.
    `mode` is the receiver's own permission class, asserted as `from-mode`: a
    session running without asking delivers a message of its own class unasked
    and holds one that asserts another class, or none, for its user. The native
    write protocol has no synchronous read receipt.
    """
    if mode is not None and mode not in PEER_MODES:
        raise ValueError(f"from-mode must be one of {PEER_MODES}")
    submitted = False
    try:
        os.kill(peer["pid"], 0)
        _owned_path(peer["socket"], "socket")
        auth = _claude_auth(peer, sessions_root)
        name = re.sub(r'["<>\x00-\x1f\x7f]', '', sender or "relay").strip() or "relay"
        # Keep the native provenance wrapper intact when quoting another message.
        body = re.sub(r"<(\/?cross-session-message\b)", r"<\\\1", text, flags=re.I)
        message_id = str(uuid.uuid4())
        attrs = f'from-name="{name}"' + (f' from-mode="{mode}"' if mode else "")
        packet = {"msgV": 1, "msg_id": message_id, "type": "user", "priority": "next",
                  "message": {"role": "user", "content":
                      f'<cross-session-message {attrs}>\n{body}\n</cross-session-message>'}}
        data = b"".join((json.dumps(p, ensure_ascii=False) + "\n").encode()
                        for p in (auth, packet))
        if len(data) > 256 * 1024:
            raise DeliveryError("message exceeds the relay's 256 KiB limit")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            sock.connect(peer["socket"])
            _verify_peer(sock, peer["pid"])
            submitted = True
            sock.sendall(data)
            # Match the macOS native sender: allow its auth/data handlers to run
            # before ending the connection. This is not a polling interval.
            time.sleep(0.15)
            sock.shutdown(socket.SHUT_WR)
            deadline = time.monotonic() + timeout
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Claude receiver did not close the connection")
                sock.settimeout(remaining)
                if not sock.recv(4096):
                    break
        return {"status": "submitted", "messageId": message_id}
    except DeliveryError:
        raise
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise DeliveryError(f"Claude peer delivery failed: {exc}", uncertain=submitted) from exc


# --- OpenCode running background service --------------------------------------
#
# OpenCode Desktop and `opencode-cli` share a single local background server.
# `service status` reports its URL when running and exits non-zero when stopped;
# checking it first guarantees we never spawn a second core. `api session.prompt`
# posts one user message with `delivery: "steer"` to the running service, using
# the service's own managed authentication.

OPENCODE_CLI_CANDIDATES = (
    "/Applications/OpenCode.app/Contents/Resources/opencode-cli",
)
_HTTP_STATUS_RE = re.compile(r"\bHTTP\s+(\d{3})\b")


def opencode_cli():
    """The opencode CLI binary, or None. OPENCODE_CLI env, bundled app, then $PATH."""
    env = os.environ.get("OPENCODE_CLI")
    for path in ((env,) if env else ()) + OPENCODE_CLI_CANDIDATES:
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return shutil.which("opencode-cli") or shutil.which("opencode")


def opencode_service_url(cli=None, *, timeout=5):
    """URL of the already-running OpenCode background service, or None if stopped."""
    cli = cli or opencode_cli()
    if not cli:
        return None
    try:
        proc = subprocess.run([cli, "service", "status"],
                              capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    line = (proc.stdout or "").strip().splitlines()
    url = line[0].strip() if line else ""
    return url if url.startswith(("http://", "https://")) else None


def _opencode_error_detail(stdout, stderr):
    """Extract a readable refusal message and HTTP status (if reported) from CLI output."""
    combined = "\n".join(part for part in (stdout, stderr) if part).strip()
    status_match = _HTTP_STATUS_RE.search(combined)
    status = int(status_match.group(1)) if status_match else None
    for line in (stdout or "").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict) and obj.get("message"):
            return str(obj["message"])[:240], status
    lines = [ln.strip() for ln in combined.splitlines() if ln.strip()]
    return (lines[0][:240] if lines else "OpenCode rejected request"), status


def send_opencode(session_id, text, *, cli=None, delivery="steer", timeout=15):
    """Submit a message to an existing OpenCode session via the running service.

    Verifies the background service is already running before invoking `api` so
    this never spawns a conflicting server. Defaults to `delivery="steer"`, which
    steers an active turn or wakes an idle session.
    """
    if delivery not in ("steer", "queue"):
        raise ValueError("delivery must be 'steer' or 'queue'")
    cli = cli or opencode_cli()
    if not cli:
        raise DeliveryError("opencode-cli not found; open OpenCode Desktop or set OPENCODE_CLI")
    if not opencode_service_url(cli, timeout=min(timeout, 5)):
        raise DeliveryError("OpenCode background service is not running; open OpenCode Desktop first")
    body = json.dumps({"text": text, "delivery": delivery}, ensure_ascii=False)
    if len(body.encode("utf-8")) > 256 * 1024:
        raise DeliveryError("message exceeds the relay's 256 KiB limit")
    cmd = [cli, "api", "session.prompt", "--param", f"sessionID={session_id}", "-d", body]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise DeliveryError("OpenCode prompt request timed out", uncertain=True) from exc
    except OSError as exc:
        raise DeliveryError(f"OpenCode delivery failed before sending: {exc}") from exc
    if proc.returncode != 0:
        detail, status = _opencode_error_detail(proc.stdout, proc.stderr)
        uncertain = (status is not None and status >= 500) or (
            status is None and any(w in detail.lower() for w in ("timeout", "timed out", "closed", "reset")))
        raise DeliveryError(f"OpenCode delivery failed: {detail}", uncertain=uncertain)
    try:
        parsed = json.loads(proc.stdout or "")
    except ValueError as exc:
        raise DeliveryError("OpenCode returned a non-JSON prompt response", uncertain=True) from exc
    data = parsed.get("data") if isinstance(parsed, dict) and isinstance(parsed.get("data"), dict) else parsed
    msg_id = data.get("id") if isinstance(data, dict) else None
    if not isinstance(msg_id, str) or not msg_id:
        raise DeliveryError("OpenCode prompt response omitted message id", uncertain=True)
    return {
        "status": "submitted",
        "messageId": msg_id,
        "session": session_id,
        "delivery": data.get("delivery") or delivery,
    }
