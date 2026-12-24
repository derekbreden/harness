#!/usr/bin/env python3
"""Unit tests for charm_lint.py covering E1xx syntax errors, W2xx warnings, and clean passes."""

import unittest
from charm_lint import lint_utterance

BASE_CHARMS = ["charm", "sleep", "photos", "love", "Oy vey", "...", "…"]


class TestCharmLint(unittest.TestCase):
    def codes(self, text: str, charms=BASE_CHARMS):
        _, diags = lint_utterance(text, charms)
        return [d.code for d in diags]

    def error_codes(self, text: str, charms=BASE_CHARMS):
        _, diags = lint_utterance(text, charms)
        return [d.code for d in diags if d.severity == "error"]

    # --- Clean syntax passes (must produce ZERO E1xx errors!) ---
    def test_valid_real_utterances_pass_syntax(self):
        self.assertEqual(
            self.error_codes("Please document [[]] as the format for new charm ((a kin to parenthetical))"),
            [],
        )
        self.assertEqual(
            self.error_codes("!!follow through each word ((and punctuation)) choice!!"),
            [],
        )
        self.assertEqual(
            self.error_codes("Be sure to use [[charm]] on **that** message ((and this one))"),
            [],
        )
        self.assertEqual(
            self.error_codes("I’d [[love]] for you to [[sleep]] on my [[photos]] ((please read into the other large running task if needed))"),
            [],
        )
        self.assertEqual(
            self.error_codes("Maybe it’s a verb we need (place or submit) << main thread\nIs that submit? << tangent"),
            [],
        )
        self.assertEqual(
            self.error_codes("In there = In the think interface."),
            [],
        )
        self.assertEqual(
            self.error_codes("Fix everything* please"),
            [],
        )
        self.assertEqual(
            self.error_codes(".... .... the walls are plenty tall!!!"),
            [],
        )

    # --- E1xx Syntax Errors ---
    def test_e101_unclosed_delimiters(self):
        self.assertIn("E101", self.error_codes("Check this ((unclosed parenthetical"))
        self.assertIn("E101", self.error_codes("Run [[sleep on my photos"))
        self.assertIn("E101", self.error_codes("!!follow through every word"))
        self.assertIn("E101", self.error_codes("Focus on *each and every word"))

    def test_e102_crossing_and_mismatched_nesting(self):
        self.assertIn("E102", self.error_codes("((check [[photos))]]"))
        self.assertIn("E102", self.error_codes("Unexpected closer ]] here"))
        self.assertIn("E102", self.error_codes("((only one close)"))

    def test_e103_empty_or_misplaced_form_literal(self):
        self.assertIn("E103", self.error_codes("Run [[]] on my photos"))
        self.assertIn("E103", self.error_codes("Do this !!!! now"))
        self.assertIn("E103", self.error_codes("Check () now"))

    def test_e104_contradictory_force_wrappers(self):
        self.assertIn("E104", self.error_codes("!!~~rewrite the whole parser~~!!"))
        self.assertIn("E104", self.error_codes("~~!!rewrite the whole parser!!~~"))

    def test_e105_orphan_postfix(self):
        self.assertIn("E105", self.error_codes("<< tangent"))
        self.assertIn("E105", self.error_codes("Fix * please"))

    def test_e106_invalid_charm_nesting(self):
        self.assertIn("E106", self.error_codes("[[sleep [[photos]]]]"))
        self.assertIn("E106", self.error_codes("[[[sleep]]]"))

    def test_e107_conflicting_margin_tags(self):
        self.assertIn("E107", self.error_codes("Do this << main thread << tangent"))

    def test_e108_incomplete_binding(self):
        self.assertIn("E108", self.error_codes("In there ="))
        self.assertIn("E108", self.error_codes("= In the think interface"))

    def test_e109_truncated_or_broken_clause(self):
        self.assertIn(
            "E109",
            self.error_codes(
                "Every aide has distinct purpose - it is a way for you to parse my written language as the programming language it is and I intend to"
            ),
        )
        self.assertIn(
            "E109",
            self.error_codes("sleep was a new key word I could to very specifically charm you"),
        )

    # --- W2xx Parse / Lexical Warnings (NOT E1xx errors!) ---
    def test_w2xx_warnings(self):
        # W201 trailing space inside ((... ))
        self.assertIn("W201", self.codes("[[Oy vey]] ((just )) please read"))
        # W202 unparenthesized multi-verb chain
        self.assertIn(
            "W202",
            self.codes(
                "A charm is a way to drive an agent to submit to order for the wand to publish the domain for all to love"
            ),
        )
        # W203 overly long [[...]] looking like ((...))
        self.assertIn("W203", self.codes("[[please audit the last five commits before touching UI]]"))
        # W204 bare charm used in prose mention without quotes
        self.assertIn("W204", self.codes("I need to say more about sleep before we finalize"))
        # W205 unhandled completion hole
        self.assertIn("W205", self.codes("I thought I might wake up to … You don't see it?"))
        # W206 lexical ambiguity
        # "aide" is the word he meant: each (( )) sends a helper (2026-12-24, 11:15)
        self.assertNotIn("W206", self.codes("Every aide has distinct purpose"))
        self.assertIn("W206", self.codes("read more into this than other agent’s have so far"))
        self.assertIn("W206", self.codes("other agent’s have missed this"))
        self.assertIn("W206", self.codes("A lot of words I use are key words [[...]] windmills."))
        # W207 charm redeclaration
        self.assertIn("W207", self.codes("Use [[sleep]] again on my photos"))


if __name__ == "__main__":
    unittest.main()
