#!/usr/bin/env python3
"""Tests for tools/local-url/local-url."""

from __future__ import annotations

import http.client
import importlib.machinery
import importlib.util
import json
import socket
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parent / "local-url"


def load_module():
    loader = importlib.machinery.SourceFileLoader("local_url_mod", str(SCRIPT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


MOD = load_module()


class LocalUrlTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.dev = self.root / "Developer"
        self.brain = self.root / "brain"
        self.codex = self.root / "codex"
        self.outside = self.root / "secret-outside"

        (self.dev / "site" / "sub").mkdir(parents=True)
        (self.dev / "site" / "search.html").write_text("<h1>Search</h1>", encoding="utf-8")
        (self.dev / "site" / "My Report.html").write_text("<h1>Spaced</h1>", encoding="utf-8")
        (self.dev / "site" / "notes.md").write_text("# Spec\n", encoding="utf-8")
        (self.dev / "site" / "sub" / "index.html").write_text("<h1>Sub Index</h1>", encoding="utf-8")
        (self.dev / "site" / "diagram.svg").write_text("<svg></svg>", encoding="utf-8")
        (self.dev / "site" / "clip.mp4").write_bytes(b"0123456789abcdef")

        # Repo-local hidden dirs that must remain browsable
        (self.dev / "bomcad" / ".local" / "review").mkdir(parents=True)
        (self.dev / "bomcad" / ".local" / "review" / "routes.html").write_text("<p>ok</p>", encoding="utf-8")
        (self.dev / "fch" / ".private" / "guide").mkdir(parents=True)
        (self.dev / "fch" / ".private" / "guide" / "plan.html").write_text("<p>ok</p>", encoding="utf-8")

        # Blocked files/dirs
        (self.dev / "site" / ".git").mkdir()
        (self.dev / "site" / ".git" / "config").write_text("secret", encoding="utf-8")
        (self.dev / "site" / ".env").write_text("KEY=1", encoding="utf-8")
        (self.dev / "site" / ".env.local").write_text("KEY=2", encoding="utf-8")
        (self.dev / "site" / "cert.pem").write_text("PEM", encoding="utf-8")
        (self.brain / "cid" / ".system_generated").mkdir(parents=True)
        (self.brain / "cid" / ".system_generated" / "log.txt").write_text("log", encoding="utf-8")
        (self.brain / "cid" / "scratch" / "app").mkdir(parents=True)
        (self.brain / "cid" / "scratch" / "app" / "index.html").write_text("<h1>Scratch</h1>", encoding="utf-8")

        # Outside file + escaping symlink
        self.outside.mkdir()
        (self.outside / "leak.txt").write_text("NOPE", encoding="utf-8")
        (self.dev / "site" / "escape.txt").symlink_to(self.outside / "leak.txt")

        # Allowed intra-root symlink
        (self.dev / "site" / "alias.html").symlink_to(self.dev / "site" / "search.html")

        self.codex.mkdir()
        self.mounts = {"dev": self.dev, "brain": self.brain, "codex": self.codex}
        self.server = MOD.DualStackLoopback(self.mounts, 0)
        self.server.start_background()
        self.port = self.server.port

    def tearDown(self) -> None:
        self.server.stop()
        self.tmp.cleanup()

    def request(
        self,
        method: str,
        path: str,
        *,
        host: str | None = None,
        headers: dict | None = None,
        ipv6: bool = False,
    ) -> tuple[int, dict[str, str], bytes]:
        addr = "::1" if ipv6 else "127.0.0.1"
        conn = http.client.HTTPConnection(addr, self.port, timeout=2)
        req_headers = dict(headers or {})
        if host is not None:
            req_headers["Host"] = host
        else:
            req_headers["Host"] = f"localhost:{self.port}"
        try:
            conn.request(method, path, headers=req_headers)
            resp = conn.getresponse()
            body = resp.read()
            hdrs = {k.lower(): v for k, v in resp.getheaders()}
            return resp.status, hdrs, body
        finally:
            conn.close()

    def test_healthz_and_ipv6_loopback(self) -> None:
        status, hdrs, body = self.request("GET", "/healthz")
        self.assertEqual(status, 200)
        self.assertIn("application/json", hdrs["content-type"])
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["ok"])
        self.assertEqual(data["port"], self.port)

        if self.server.v6 is not None:
            status6, _, body6 = self.request("GET", "/healthz", host=f"[::1]:{self.port}", ipv6=True)
            self.assertEqual(status6, 200)
            self.assertTrue(json.loads(body6.decode("utf-8"))["ok"])

    def test_serves_html_svg_md_and_no_store(self) -> None:
        status, hdrs, body = self.request("GET", "/dev/site/search.html")
        self.assertEqual(status, 200)
        self.assertEqual(hdrs["content-type"], "text/html; charset=utf-8")
        self.assertEqual(hdrs["cache-control"], "no-store")
        self.assertEqual(body, b"<h1>Search</h1>")

        status, hdrs, _ = self.request("GET", "/dev/site/diagram.svg")
        self.assertEqual(status, 200)
        self.assertEqual(hdrs["content-type"], "image/svg+xml; charset=utf-8")

        # Markdown renders in-tab as UTF-8 text instead of triggering a Chrome download
        status, hdrs, _ = self.request("GET", "/dev/site/notes.md")
        self.assertEqual(status, 200)
        self.assertEqual(hdrs["content-type"], "text/plain; charset=utf-8")

        status, hdrs, body = self.request("GET", "/dev/site/My%20Report.html")
        self.assertEqual(status, 200)
        self.assertEqual(body, b"<h1>Spaced</h1>")

    def test_directory_redirect_index_and_listing(self) -> None:
        status, hdrs, _ = self.request("GET", "/dev/site/sub")
        self.assertEqual(status, 302)
        self.assertEqual(hdrs["location"], "/dev/site/sub/")

        status, _, body = self.request("GET", "/dev/site/sub/")
        self.assertEqual(status, 200)
        self.assertEqual(body, b"<h1>Sub Index</h1>")

        status, hdrs, body = self.request("GET", "/dev/site/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", hdrs["content-type"])
        text = body.decode("utf-8")
        self.assertIn("search.html", text)
        self.assertNotIn(".env", text)
        self.assertNotIn(".git", text)
        self.assertNotIn("cert.pem", text)

    def test_local_and_private_repo_dirs_allowed(self) -> None:
        status, _, body = self.request("GET", "/dev/bomcad/.local/review/routes.html")
        self.assertEqual(status, 200)
        self.assertEqual(body, b"<p>ok</p>")

        status, _, body = self.request("GET", "/dev/fch/.private/guide/plan.html")
        self.assertEqual(status, 200)
        self.assertEqual(body, b"<p>ok</p>")

        status, _, body = self.request("GET", "/brain/cid/scratch/app/")
        self.assertEqual(status, 200)
        self.assertEqual(body, b"<h1>Scratch</h1>")

    def test_security_blocks_traversal_secrets_host_and_post(self) -> None:
        for path in (
            "/dev/site/.git/config",
            "/dev/site/.env",
            "/dev/site/.env.local",
            "/dev/site/cert.pem",
            "/dev/site/escape.txt",
            "/dev/site/../../secret-outside/leak.txt",
            "/dev/site/%2e%2e/%2e%2e/secret-outside/leak.txt",
            "/brain/cid/.system_generated/log.txt",
        ):
            status, _, _ = self.request("GET", path)
            self.assertEqual(status, 403, f"expected 403 for {path}, got {status}")

        # Intra-root symlink still works
        status, _, body = self.request("GET", "/dev/site/alias.html")
        self.assertEqual(status, 200)
        self.assertEqual(body, b"<h1>Search</h1>")

        # DNS rebinding Host rejected
        status, _, _ = self.request("GET", "/dev/site/search.html", host="evil.example:4777")
        self.assertEqual(status, 403)

        # Write verbs refused
        status, hdrs, _ = self.request("POST", "/dev/site/search.html")
        self.assertEqual(status, 405)
        self.assertEqual(hdrs["allow"], "GET, HEAD")

    def test_older_work_kept_in_icloud_still_opens(self) -> None:
        kept = self.root / "kept"
        (kept / "cid" / ".system_generated").mkdir(parents=True)
        (kept / "cid" / "page.html").write_text("<h1>Moved</h1>", encoding="utf-8")
        (kept / "cid" / ".system_generated" / "log.txt").write_text("log", encoding="utf-8")
        page = self.brain / "cid" / "page.html"
        page.symlink_to(kept / "cid" / "page.html")
        (self.brain / "cid" / "log.txt").symlink_to(kept / "cid" / ".system_generated" / "log.txt")
        self.assertEqual(self.request("GET", "/brain/cid/page.html")[0], 403)
        with mock.patch.object(MOD, "kept_roots", lambda: [kept]):
            status, _, body = self.request("GET", "/brain/cid/page.html")
            self.assertEqual((status, body), (200, b"<h1>Moved</h1>"))
            self.assertEqual(MOD.path_to_url(str(page), self.mounts, 4777), "http://localhost:4777/brain/cid/page.html")
            self.assertEqual(self.request("GET", "/brain/cid/log.txt")[0], 403)
            self.assertEqual(self.request("GET", "/dev/site/escape.txt")[0], 403)

    def test_a_file_it_may_not_read_is_answered(self) -> None:
        shut = self.dev / "site" / "shut.html"
        shut.write_text("<p>shut</p>", encoding="utf-8")
        shut.chmod(0)
        self.assertEqual(self.request("GET", "/dev/site/shut.html")[0], 403)

    def test_byte_ranges_and_head(self) -> None:
        status, hdrs, body = self.request("GET", "/dev/site/clip.mp4", headers={"Range": "bytes=4-9"})
        self.assertEqual(status, 206)
        self.assertEqual(hdrs["content-range"], "bytes 4-9/16")
        self.assertEqual(hdrs["content-length"], "6")
        self.assertEqual(body, b"456789")

        status, hdrs, body = self.request("GET", "/dev/site/clip.mp4", headers={"Range": "bytes=-4"})
        self.assertEqual(status, 206)
        self.assertEqual(body, b"cdef")

        status, _, _ = self.request("GET", "/dev/site/clip.mp4", headers={"Range": "bytes=99-120"})
        self.assertEqual(status, 416)

        status, hdrs, body = self.request("HEAD", "/dev/site/search.html")
        self.assertEqual(status, 200)
        self.assertEqual(hdrs["content-length"], "15")
        self.assertEqual(body, b"")

    def test_path_to_url_variants(self) -> None:
        p = self.dev / "site" / "My Report.html"
        self.assertEqual(
            MOD.path_to_url(str(p), self.mounts, self.port),
            f"http://localhost:{self.port}/dev/site/My%20Report.html",
        )
        self.assertEqual(
            MOD.path_to_url(f"file://{p}#section", self.mounts, self.port),
            f"http://localhost:{self.port}/dev/site/My%20Report.html#section",
        )
        self.assertEqual(
            MOD.path_to_url(f"{self.dev / 'site' / 'search.html'}?q=1#top", self.mounts, self.port),
            f"http://localhost:{self.port}/dev/site/search.html?q=1#top",
        )
        self.assertEqual(
            MOD.path_to_url(str(self.dev / "site" / "sub"), self.mounts, self.port),
            f"http://localhost:{self.port}/dev/site/sub/",
        )
        with self.assertRaises(ValueError):
            MOD.path_to_url(str(self.dev / "site" / ".env"), self.mounts, self.port)
        with self.assertRaises(ValueError):
            MOD.path_to_url(str(self.outside / "leak.txt"), self.mounts, self.port)
        with self.assertRaises(ValueError):
            MOD.path_to_url(str(self.dev / "site" / "missing.html"), self.mounts, self.port)


if __name__ == "__main__":
    unittest.main()
