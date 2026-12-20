"""Unit tests for craft/cold-arrival/cold_arrival.py."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cold_arrival as ca


class BareBriefTests(unittest.TestCase):
    def test_accepts_minimal_bare_brief(self) -> None:
        brief = ca.build_bare_brief(
            {
                "channel": "app-store",
                "trigger": "Play cards with family",
                "url": "http://localhost:4777/dev/familycardhouse/bars/ux/arrival/index.html",
                "device": "phone",
            }
        )
        self.assertEqual(brief["channel"], "app-store")
        self.assertEqual(brief["trigger"], "Play cards with family")
        prompt = ca.render_bare_prompt(brief)
        self.assertIn("Play cards with family", prompt)
        self.assertIn("competitor", prompt)

    def test_rejects_story_contamination_keys(self) -> None:
        with self.assertRaises(ValueError):
            ca.build_bare_brief(
                {
                    "channel": "google-search",
                    "trigger": "3d printing cost calculator",
                    "url": "http://localhost:4777/dev/example/search.html",
                    "story": "A coworker wants 8 planters",
                }
            )

    def test_rejects_multiline_trigger(self) -> None:
        with self.assertRaises(ValueError):
            ca.build_bare_brief(
                {
                    "channel": "google-search",
                    "trigger": "3d printing\nwith extra story",
                    "url": "http://localhost:4777/dev/example/search.html",
                }
            )


class RenderThresholdTests(unittest.TestCase):
    def test_render_google_search(self) -> None:
        html_out = ca.render_threshold_html(
            {
                "channel": "google-search",
                "trigger": "3d printing cost calculator",
                "results": [
                    {
                        "ours": True,
                        "sponsored": True,
                        "site": "howmuchshouldichargefor.com",
                        "display_url": "https://howmuchshouldichargefor.com › 3d-printing-cost",
                        "title": "3D Printing Cost Calculator",
                        "description": "See real filament and power cost live.",
                        "href": "landing.html",
                        "sitelinks": [{"title": "Quote a Buyer", "description": "Copy a clean reply.", "href": "landing.html#quote"}],
                    },
                    {
                        "ours": False,
                        "site": "Prusa",
                        "display_url": "https://blog.prusa3d.com",
                        "title": "3D Printing Price Calculator",
                        "description": "Calculate material cost.",
                        "url": "https://blog.prusa3d.com/calc",
                    },
                ],
            }
        )
        self.assertIn("3d printing cost calculator - Google Search", html_out)
        self.assertIn("Sponsored", html_out)
        self.assertIn("landing.html", html_out)
        self.assertIn("Prusa", html_out)

    def test_render_app_store_with_screen_graph(self) -> None:
        html_out = ca.render_threshold_html(
            {
                "channel": "app-store",
                "trigger": "Play cards with family",
                "app": {
                    "name": "Family Card House",
                    "subtitle": "Play cards on video · No ads",
                    "developer": "Derek Bredensteiner",
                    "category": "Card",
                    "screenshots": ["a.png", "b.png", "c.png"],
                },
                "rivals_below": [{"name": "Classic Solitaire", "subtitle": "Card games"}],
                "splash": {"bg": "#071E18", "duration_ms": 600},
                "start_screen": "welcome",
                "screens": {
                    "welcome": {
                        "title": "Welcome",
                        "image": "welcome.png",
                        "hotspots": [{"label": "Play", "box": [10, 45, 80, 10], "to": "solo"}],
                    },
                    "solo": {"title": "Play solo", "image": "solo.png", "hotspots": []},
                },
            }
        )
        self.assertIn("Play cards with family", html_out)
        self.assertIn("Family Card House", html_out)
        self.assertIn("viewSplash", html_out)
        self.assertIn("ios-ring", html_out)
        self.assertIn("Classic Solitaire", html_out)

    def test_render_other_channels(self) -> None:
        for spec in (
            {"channel": "play-store", "trigger": "family cards", "app": {"name": "Family Card House"}, "landing_url": "app.html"},
            {"channel": "text-invite", "sender": "Mom", "trigger": "Join Pitch!", "link": {"title": "Sunday Table", "href": "join.html"}},
            {"channel": "email-inbox", "sender": "Shop", "trigger": "Estimate ready", "body": "Here is your estimate.", "landing_url": "est.html"},
            {"channel": "desktop-download", "app_name": "Family Card House", "filename": "FCH.dmg", "landing_url": "home.html"},
        ):
            out = ca.render_threshold_html(spec)
            self.assertIn("<!doctype html>", out)

    def test_rejects_spoiler_text_in_rendered_html(self) -> None:
        with self.assertRaises(ValueError):
            ca.render_threshold_html(
                {
                    "channel": "google-search",
                    "trigger": "test query",
                    "results": [
                        {
                            "ours": True,
                            "site": "example.com",
                            "title": "Click here to test our app",
                            "description": "Spoiler text",
                            "href": "landing.html",
                        }
                    ],
                }
            )


class SyncValidateAndEvalTests(unittest.TestCase):
    def test_sync_validate_and_dry_run_eval(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            arr_dir = root / "arrivals" / "demo-search"
            arr_dir.mkdir(parents=True)
            (arr_dir / "01-search.png").write_bytes(b"\x89PNG\r\n\x1a\n")
            (arr_dir / "02-landing.png").write_bytes(b"\x89PNG\r\n\x1a\n")
            entry_html = arr_dir / "search.html"
            entry_html.write_text(
                ca.render_threshold_html(
                    {
                        "channel": "google-search",
                        "trigger": "demo calculator",
                        "results": [
                            {
                                "ours": True,
                                "sponsored": True,
                                "site": "example.com",
                                "title": "Demo Calculator",
                                "description": "Instant answer.",
                                "href": "landing.html",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            meta = {
                "slug": "demo-search",
                "title": "Demo Google Search Arrival",
                "date": "2026-12-20",
                "channel": "google-search",
                "project": "demo",
                "device": "phone",
                "trigger": "demo calculator",
                "entry_path": "search.html",
                "public_safe": True,
                "summary": "Offline SERP clicking into live landing.",
                "steps": [
                    {"label": "Google Search", "note": "Sponsored ad among rivals", "image": "01-search.png"},
                    {"label": "Landing", "note": "First screen", "image": "02-landing.png"},
                ],
                "verbatim_reactions": [{"speaker": "Derek", "text": "What are you asking me for here?"}],
                "catches": [
                    {
                        "id": "input-first",
                        "name": "Missing first-input affordance",
                        "symptom": "Pre-loaded total obscured what input to type first.",
                        "fix": "Lead with clear starting choices.",
                        "excerpt": "What are you asking me for here?",
                    }
                ],
                "lessons": ["Start outside the landing page."],
            }
            (arr_dir / "arrival.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")

            # Before sync, validate fails on missing index/gallery
            errs_before = ca.validate_all(root)
            self.assertTrue(any("index.md" in e for e in errs_before))

            # After sync, validate passes cleanly
            (root / "references").mkdir(parents=True, exist_ok=True)
            (root / "references" / "index.md").write_text(ca.render_index_md(ca.discover_arrivals(root)), encoding="utf-8")
            (root / "gallery.html").write_text(ca.render_gallery_html(root, ca.discover_arrivals(root)), encoding="utf-8")
            self.assertEqual(ca.validate_all(root), [])

            # Dry-run eval writes clean packet and eval.html
            eval_dir = ca.run_eval(root, "demo-search", "dry-run")
            self.assertTrue((eval_dir / "packet.json").is_file())
            self.assertTrue((eval_dir / "prompt.txt").is_file())
            self.assertTrue((eval_dir / "eval.html").is_file())
            packet = json.loads((eval_dir / "packet.json").read_text(encoding="utf-8"))
            self.assertEqual(set(packet["brief"].keys()), {"channel", "trigger", "url", "device"})
            self.assertEqual(packet["staged_images"], ["step-01.png", "step-02.png"])


if __name__ == "__main__":
    unittest.main()
