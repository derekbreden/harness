#!/usr/bin/env python3
"""Send actionable email notifications directly to the user's inbox (Gmail SMTP via lockbox).

Designed for background LaunchAgents and coding agents to deliver items that
genuinely require human attention into an Inbox Zero email workflow instead of
polluting macOS Notification Center.

Personal email addresses live strictly outside this repo in
~/.config/notify-derek/config.json; the SMTP app password lives in the macOS
login keychain via `lockbox` (`gmail-app-password`).
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from email.message import EmailMessage
import json
import os
from pathlib import Path
import shutil
import smtplib
import socket
import ssl
import subprocess
import sys
import tempfile
import time


CONFIG_DIR = Path(os.environ.get("NOTIFY_DEREK_CONFIG_DIR", os.path.expanduser("~/.config/notify-derek")))
CONFIG_PATH = CONFIG_DIR / "config.json"
STATE_DIR = Path(os.environ.get("NOTIFY_DEREK_STATE_DIR", os.path.expanduser("~/.local/state/notify-derek")))
DEDUP_PATH = STATE_DIR / "dedup.json"
OUTBOX_PATH = STATE_DIR / "outbox.jsonl"

DEFAULT_CONFIG = {
    "to_email": "",
    "from_email": "",
    "from_name": "Mac Automation",
    "smtp_host": "smtp.gmail.com",
    "smtp_port": 465,
    "lockbox_secret": "gmail-app-password",
    "env_var": "GMAIL_APP_PASSWORD",
    "subject_prefix": "[Mac]",
}


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def local_now_human() -> str:
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M %Z")


def _atomic_write_json(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, indent=2, sort_keys=True)
            fh.write("\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _load_json(path: Path, default):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, type(default)) else default
    except (OSError, ValueError):
        return default


def load_config(path: Path = CONFIG_PATH) -> dict:
    cfg = dict(DEFAULT_CONFIG)
    if path.is_file():
        cfg.update(_load_json(path, {}))
    return cfg


def _find_lockbox() -> str | None:
    found = shutil.which("lockbox")
    if found:
        return found
    fb = os.path.expanduser("~/.local/bin/lockbox")
    return fb if os.path.isfile(fb) and os.access(fb, os.X_OK) else None


def _has_lockbox_secret(secret_name: str) -> bool:
    cli = _find_lockbox()
    if not cli:
        return False
    try:
        return subprocess.run([cli, "has", secret_name], capture_output=True, timeout=10).returncode == 0
    except Exception:
        return False


def _read_smtp_password(cfg: dict) -> str | None:
    """Resolve SMTP password from env (preferred via `lockbox run -e`) or directly via `lockbox get`."""
    env_var = cfg.get("env_var") or "GMAIL_APP_PASSWORD"
    val = os.environ.get(env_var) or ""
    if not val:
        secret_name = cfg.get("lockbox_secret") or "gmail-app-password"
        cli = _find_lockbox()
        if cli:
            try:
                proc = subprocess.run([cli, "get", secret_name], capture_output=True, text=True, timeout=10)
                if proc.returncode == 0:
                    val = proc.stdout
            except Exception:
                pass
    # Google displays App Passwords as 4 space-separated 4-char groups; strip whitespace cleanly.
    cleaned = "".join((val or "").split())
    return cleaned or None


def build_email_message(
    cfg: dict,
    *,
    source: str,
    subject: str,
    body: str,
    action: str = "",
    timestamp_str: str | None = None,
) -> EmailMessage:
    to_email = (cfg.get("to_email") or "").strip()
    from_email = (cfg.get("from_email") or to_email).strip()
    from_name = (cfg.get("from_name") or "Mac Automation").strip()
    prefix = (cfg.get("subject_prefix") or "[Mac]").strip()

    tag = f"{prefix.rstrip(']')} · {source}]" if (prefix.startswith("[") and prefix.endswith("]") and source) else (
        f"[{source}]" if source else prefix
    )
    full_subject = f"{tag} {subject}".strip()

    lines: list[str] = []
    if action.strip():
        lines.append(f"Action needed: {action.strip()}")
        lines.append("")
    if body.strip():
        lines.append(body.strip())
        lines.append("")
    host = socket.gethostname()
    when = timestamp_str or local_now_human()
    lines.append(f"— {source or 'Mac'} on {host} · {when}")

    msg = EmailMessage()
    msg["From"] = f"{from_name} <{from_email}>" if from_name else from_email
    msg["To"] = to_email
    msg["Subject"] = full_subject
    msg.set_content("\n".join(lines).rstrip() + "\n")
    return msg


def send_smtp_email(cfg: dict, msg: EmailMessage, password: str, *, smtp_cls=smtplib.SMTP_SSL) -> None:
    host = cfg.get("smtp_host") or "smtp.gmail.com"
    port = int(cfg.get("smtp_port") or 465)
    username = (cfg.get("from_email") or cfg.get("to_email") or "").strip()
    ctx = ssl.create_default_context()
    with smtp_cls(host, port, timeout=20, context=ctx) as server:
        server.login(username, password)
        server.send_message(msg)


def _is_throttled(dedup_key: str, cooldown_hours: float, dedup_path: Path = DEDUP_PATH) -> bool:
    if not dedup_key or cooldown_hours <= 0:
        return False
    state = _load_json(dedup_path, {})
    last_ts = float((state.get(dedup_key) or {}).get("last_sent_ts") or 0)
    return (time.time() - last_ts) < cooldown_hours * 3600.0


def _mark_sent(dedup_key: str, subject: str, dedup_path: Path = DEDUP_PATH):
    if not dedup_key:
        return
    state = _load_json(dedup_path, {})
    state[dedup_key] = {"last_sent_ts": time.time(), "last_sent_at": utc_now_iso(), "subject": subject}
    _atomic_write_json(dedup_path, state)


def clear_dedup_key(dedup_key: str, dedup_path: Path = DEDUP_PATH) -> bool:
    state = _load_json(dedup_path, {})
    if dedup_key in state:
        state.pop(dedup_key, None)
        _atomic_write_json(dedup_path, state)
        return True
    return False


def _load_outbox(outbox_path: Path = OUTBOX_PATH) -> list[dict]:
    if not outbox_path.is_file():
        return []
    out = []
    for line in outbox_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def _save_outbox(items: list[dict], outbox_path: Path = OUTBOX_PATH):
    outbox_path.parent.mkdir(parents=True, exist_ok=True)
    if not items:
        outbox_path.unlink(missing_ok=True)
        return
    fd, tmp = tempfile.mkstemp(prefix=".outbox.", dir=str(outbox_path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            for item in items:
                fh.write(json.dumps(item, ensure_ascii=False) + "\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, outbox_path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _enqueue_outbox(record: dict, outbox_path: Path = OUTBOX_PATH):
    items = _load_outbox(outbox_path)
    dk = record.get("dedup_key") or ""
    if dk:
        items = [it for it in items if it.get("dedup_key") != dk]
    items.append(record)
    # Cap queued outbox to last 50 items so offline streaks never grow unbounded.
    _save_outbox(items[-50:], outbox_path)


def flush_outbox(
    cfg: dict,
    *,
    password: str | None = None,
    outbox_path: Path = OUTBOX_PATH,
    dedup_path: Path = DEDUP_PATH,
    smtp_cls=smtplib.SMTP_SSL,
) -> dict:
    items = _load_outbox(outbox_path)
    if not items:
        return {"sent": 0, "remaining": 0}
    pwd = password if password is not None else _read_smtp_password(cfg)
    if not pwd or not (cfg.get("to_email") or "").strip():
        return {"sent": 0, "remaining": len(items), "reason": "unconfigured"}

    sent = 0
    remaining = []
    for idx, item in enumerate(items):
        msg = build_email_message(
            cfg,
            source=item.get("source") or "",
            subject=item.get("subject") or "Notification",
            body=item.get("body") or "",
            action=item.get("action") or "",
            timestamp_str=item.get("queued_at_human"),
        )
        try:
            send_smtp_email(cfg, msg, pwd, smtp_cls=smtp_cls)
            _mark_sent(item.get("dedup_key") or "", item.get("subject") or "", dedup_path)
            sent += 1
        except Exception as exc:
            remaining.extend(items[idx:])
            _save_outbox(remaining, outbox_path)
            return {"sent": sent, "remaining": len(remaining), "error": str(exc)}
    _save_outbox([], outbox_path)
    return {"sent": sent, "remaining": 0}


def send_notification(
    cfg: dict,
    *,
    source: str,
    subject: str,
    body: str,
    action: str = "",
    dedup_key: str = "",
    cooldown_hours: float = 0.0,
    queue_on_fail: bool = True,
    password: str | None = None,
    dedup_path: Path = DEDUP_PATH,
    outbox_path: Path = OUTBOX_PATH,
    smtp_cls=smtplib.SMTP_SSL,
) -> dict:
    """Send an actionable email (or queue it on transient/config error); never touches Notification Center."""
    if _is_throttled(dedup_key, cooldown_hours, dedup_path):
        return {"status": "throttled", "sent": False}

    to_email = (cfg.get("to_email") or "").strip()
    pwd = password if password is not None else _read_smtp_password(cfg)
    record = {
        "source": source,
        "subject": subject,
        "body": body,
        "action": action,
        "dedup_key": dedup_key,
        "queued_at": utc_now_iso(),
        "queued_at_human": local_now_human(),
    }

    if not to_email or not pwd:
        reason = "missing_to_email" if not to_email else "missing_lockbox_secret"
        if queue_on_fail:
            _enqueue_outbox(record, outbox_path)
        return {"status": "queued" if queue_on_fail else "unconfigured", "sent": False, "reason": reason}

    # Try flushing any earlier queued items first when we're online
    flush_outbox(cfg, password=pwd, outbox_path=outbox_path, dedup_path=dedup_path, smtp_cls=smtp_cls)

    msg = build_email_message(cfg, source=source, subject=subject, body=body, action=action)
    try:
        send_smtp_email(cfg, msg, pwd, smtp_cls=smtp_cls)
        _mark_sent(dedup_key, subject, dedup_path)
        return {"status": "sent", "sent": True, "to": to_email}
    except Exception as exc:
        if queue_on_fail:
            _enqueue_outbox(record, outbox_path)
        return {"status": "queued" if queue_on_fail else "error", "sent": False, "error": str(exc)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="notify-derek", description=__doc__)
    ap.add_argument("--config", help=f"config file path (default: {CONFIG_PATH})")
    ap.add_argument("--init", metavar="EMAIL", help="write local config.json targeting EMAIL")
    ap.add_argument("--status", action="store_true", help="show email notifier readiness and queued outbox count")
    ap.add_argument("--test", action="store_true", help="send a quick test email now")
    ap.add_argument("--flush", action="store_true", help="flush any queued outbox emails now")
    ap.add_argument("--clear-key", metavar="KEY", help="clear a dedup cooldown key (e.g. on recovery)")
    ap.add_argument("--source", default="", help="origin tool or agent name (e.g. 'Claude Chat Sync')")
    ap.add_argument("--subject", default="", help="short actionable subject line")
    ap.add_argument("--action", default="", help="one-line statement of what needs Derek's action")
    ap.add_argument("--body", default="", help="body text (reads stdin if '-' or omitted when piped)")
    ap.add_argument("--dedup-key", default="", help="optional dedup key for cooldown throttling")
    ap.add_argument("--cooldown-hours", type=float, default=0.0, help="suppress duplicates for this many hours")
    ap.add_argument("--no-queue", action="store_true", help="do not enqueue to outbox on failure")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    cfg_path = Path(args.config) if args.config else CONFIG_PATH
    cfg = load_config(cfg_path)

    if args.init:
        cfg["to_email"] = args.init.strip()
        cfg["from_email"] = args.init.strip()
        _atomic_write_json(cfg_path, cfg)
        print(f"Configured {cfg_path} -> {cfg['to_email']}")
        secret = cfg.get("lockbox_secret") or "gmail-app-password"
        if not _has_lockbox_secret(secret):
            print(f"Next: run `lockbox set {secret} --env {cfg.get('env_var') or 'GMAIL_APP_PASSWORD'}` with a Google App Password.")
        return 0

    if args.clear_key:
        cleared = clear_dedup_key(args.clear_key)
        if args.json:
            print(json.dumps({"cleared": cleared, "key": args.clear_key}))
        return 0

    if args.status:
        secret = cfg.get("lockbox_secret") or "gmail-app-password"
        has_secret = bool(os.environ.get(cfg.get("env_var") or "GMAIL_APP_PASSWORD")) or _has_lockbox_secret(secret)
        queued = len(_load_outbox())
        out = {
            "configured": bool(cfg.get("to_email")),
            "to_email": cfg.get("to_email") or None,
            "smtp_host": cfg.get("smtp_host"),
            "lockbox_secret": secret,
            "secret_present": has_secret,
            "ready": bool(cfg.get("to_email") and has_secret),
            "queued_outbox": queued,
            "config_path": str(cfg_path),
        }
        if args.json:
            print(json.dumps(out, indent=2))
        else:
            print(f"Ready:          {'yes' if out['ready'] else 'no'}")
            print(f"Recipient:      {out['to_email'] or '(unconfigured)'}")
            print(f"Keychain key:   {secret} ({'OK' if has_secret else 'MISSING — run: lockbox set ' + secret + ' --env GMAIL_APP_PASSWORD'})")
            print(f"Queued outbox:  {queued}")
        return 0

    if args.flush:
        res = flush_outbox(cfg)
        print(json.dumps(res) if args.json else f"Flushed: {res}")
        return 0 if res.get("remaining", 0) == 0 else 1

    if args.test:
        res = send_notification(
            cfg,
            source="notify-derek",
            subject="Inbox Zero email notifications are live",
            action="Archive this test message — your Mac and agents can now email you here instead of using macOS banners.",
            body="Sent via Gmail SMTP using the app password stored in lockbox.",
            queue_on_fail=False,
        )
        if args.json:
            print(json.dumps(res, indent=2))
        elif res.get("sent"):
            print(f"Sent test email to {res['to']}")
        else:
            secret = cfg.get("lockbox_secret") or "gmail-app-password"
            sys.stderr.write(f"Could not send test email: {res}\n")
            if res.get("reason") == "missing_lockbox_secret":
                sys.stderr.write(f"Create a Google App Password and run:\n  lockbox set {secret} --env GMAIL_APP_PASSWORD\n")
        return 0 if res.get("sent") else 1

    if not args.subject:
        ap.print_help()
        return 2

    body = args.body
    if body == "-" or (not body and not sys.stdin.isatty()):
        body = sys.stdin.read()

    res = send_notification(
        cfg,
        source=args.source,
        subject=args.subject,
        body=body,
        action=args.action,
        dedup_key=args.dedup_key,
        cooldown_hours=args.cooldown_hours,
        queue_on_fail=not args.no_queue,
    )
    if args.json:
        print(json.dumps(res))
    elif res.get("status") == "error":
        sys.stderr.write(f"notify-derek error: {res.get('error')}\n")
    return 0 if res.get("status") in ("sent", "throttled", "queued") else 1


if __name__ == "__main__":
    sys.exit(main())
