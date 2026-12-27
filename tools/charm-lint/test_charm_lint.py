#!/usr/bin/env python3
"""Unit tests for charm_lint.py covering E1xx syntax errors, W2xx warnings, and clean passes."""

import io
import unittest
from contextlib import redirect_stdout
from charm_lint import analyze_utterance, format_report, lint_utterance, main, render_for_speech

BASE_CHARMS = ["charm", "sleep", "photos", "love", "Oy vey", "...", "…"]


class TestCharmLint(unittest.TestCase):
    def codes(self, text: str, charms=BASE_CHARMS):
        _, diags = lint_utterance(text, charms)
        return [d.code for d in diags]

    def test_registered_long_form_and_initials(self):
        names = ["pddb", "please dig deeper and broader"]
        self.assertEqual(self.codes("[[pddb]][[please dig deeper and broader]]", names),
                         ["W207", "W207"])
        for name in names:
            self.assertEqual(self.codes(name, names), [])
            self.assertNotIn("W203", self.codes("[[" + name.upper() + "]]", names))

    def error_codes(self, text: str, charms=BASE_CHARMS):
        _, diags = lint_utterance(text, charms)
        return [d.code for d in diags if d.severity == "error"]

    # --- Clean syntax passes (must produce ZERO E1xx errors!) ---
    def test_first_close_distinguishes_an_order_in_an_aside_from_the_reverse(self):
        for text, kind, inside in [
            ("(((A))B((C)))", "paren", [("double_paren", "A", 2), ("double_paren", "C", 8)]),
            ("(((A)B((C))))", "double_paren", [("paren", "A", 3), ("double_paren", "C", 7)]),
            ("(((A)))", "double_paren", [("paren", "A", 3)]),
        ]:
            with self.subTest(text=text):
                root, diagnostics = lint_utterance(text + " after", BASE_CHARMS)
                self.assertEqual([d.code for d in diagnostics if d.severity == "error"], [])
                outer, = root.children
                self.assertEqual(outer.kind, kind)
                self.assertEqual([(child.kind, child.text, child.col) for child in outer.children], inside)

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
        self.assertIn("E101", self.error_codes("Run [[sleep on my photos"))
        self.assertIn("E101", self.error_codes("!!follow through every word"))
        self.assertIn("E101", self.error_codes("Focus on *each and every word"))

    def test_open_without_a_close_is_his_and_holds_the_rest(self):
        # Derek, 2026-12-24: "A plain bare `(` is the indicator for the end of careful spelling."
        for his in (
            "How I write a spell:\n\n- feel each reason for each word and utter (only) once certain it is "
            "necessary for your understanding\n\n(To write a spell for you I do that. For you to write a spell "
            "to me, you must find a way to do the same (or a similar",
            "The river taught me to wait.\n\n((And I get a feeling that [[my self]] wants "
            "to be appended to that spell\n\n(My self being a superset of my biography at least … so may be not private",
            "Check this ((unclosed parenthetical",
        ):
            self.assertEqual(analyze_utterance(his, BASE_CHARMS).diagnostics, [], his)
        tree = analyze_utterance("One line\n\n((A [[kin]]\n\n(B (c) d (e", BASE_CHARMS).root.to_sexp()
        self.assertEqual(
            tree, '(utterance (open_double_paren (charm "kin") (open_paren (paren "c") (open_paren "e"))))'
        )

    def test_other_marks_left_open_are_still_e101_inside_an_open(self):
        res = analyze_utterance("(Run [[sleep on my photos (or a similar", BASE_CHARMS)
        self.assertEqual([d.span[:7] for d in res.diagnostics if d.code == "E101"], ["[[sleep"])
        self.assertIn('(open_paren "or a similar")', res.root.to_sexp())

    def test_pause_can_continue_across_end_of_careful_spelling(self):
        text = (
            "I punctuate gibberish that I ramble after you misunderstood me to ...\n\n"
            "( Attempt to build (instruction) bridges so I can (speak|write|tap..etc) "
            "to you more tersely and be well understood."
        )
        result = analyze_utterance(text, BASE_CHARMS)
        self.assertEqual(result.diagnostics, [])
        self.assertEqual(
            result.root.to_sexp(),
            '(utterance (open_paren (paren "instruction") (paren "speak|write|tap..etc")))',
        )
        for more in ("\n(Show me which one", "\n  \n  (\nShow me which one"):
            self.assertNotIn("W205", self.codes("I marked this to …" + more))

    def test_later_close_keeps_the_tangent_and_the_closed_aside(self):
        result = analyze_utterance("Use my words ...\n\n(\nthese too) please", BASE_CHARMS)
        self.assertEqual(result.diagnostics, [])
        self.assertIn('(paren ', result.root.to_sexp())
        self.assertIn("W205", self.codes("Use my words ...\n(these too) please"))

    def test_only_the_pause_before_his_open_is_accounted_for(self):
        for more in (
            "", "\n(", "\n(a closed aside)", "\n> (quoted", "\n```\n(code\n```",
            "\n(\n> only a quote", "\nAnother thought.\n( And ...",
        ):
            result = analyze_utterance("I marked this to ..." + more, BASE_CHARMS)
            self.assertIn(1, [d.line for d in result.diagnostics if d.code == "W205"], more)
        result = analyze_utterance("Wait ...  \n( I meant …", BASE_CHARMS)
        self.assertEqual([(d.code, d.line, d.col, d.span) for d in result.diagnostics], [("W205", 2, 11, "…")])
        self.assertIn("E101", self.codes("I marked this to ...\n\n( Show [[this"))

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

    # --- v0.2 Soft-warn, Tapped vs. Voice-Transcribed Channels, & Spoken Spells ---
    def test_prefix_empty_paren_mixed_tapped_and_voice_message(self):
        msg = (
            "Foo [[is an app]] for [[casting spells]]\n\n"
            "Drafts will highlight magic words and taps will define them\n\n"
            "Syntax errors will [[warn]] softly\n\n"
            "() What follows inside of these parentheses is a voice transcribed rant. "
            "And that's that warn means that you tell the user but do not stop them. "
            "I might repeat that again because that is a spell. Tell the user but do not stop them. "
            "That was the spell, end spell. And then display initial definitions back on the next draft"
        )
        res = analyze_utterance(msg, BASE_CHARMS)
        codes = [d.code for d in res.diagnostics]
        error_codes = [d.code for d in res.diagnostics if d.severity == "error"]
        self.assertEqual(error_codes, [])
        self.assertNotIn("E103", codes)
        self.assertIn("W208", codes)
        w208 = [d for d in res.diagnostics if d.code == "W208"][0]
        self.assertEqual((w208.line, w208.col, w208.channel, w208.blocking), (7, 1, "voice", False))
        self.assertEqual([c.channel for c in res.channels], ["tapped", "tapped", "tapped", "voice"])
        self.assertEqual(len(res.spoken_spells), 1)
        self.assertEqual(res.spoken_spells[0].text, "Tell the user but do not stop them.")
        self.assertIn('(spoken_spell "Tell the user but do not stop them.")', res.root.to_sexp())

    def test_midline_and_lone_empty_paren_still_e103_soft(self):
        for sample in ("Check () now", "()"):
            res = analyze_utterance(sample, BASE_CHARMS)
            e103 = [d for d in res.diagnostics if d.code == "E103"]
            self.assertEqual(len(e103), 1)
            self.assertFalse(e103[0].blocking)

    def test_empty_paren_that_names_the_mark_is_no_error(self):
        his = "(Please also tell me if () as things I’d like to drop but I need you (all) to specifically tell me"
        self.assertEqual(self.error_codes(his), [])
        self.assertEqual(self.error_codes("() marks what I would drop"), [])
        self.assertIn("E103", self.error_codes("Fix the () title"))

    def test_reading_warnings_follow_the_live_words(self):
        chain = "Here is a way to drive an agent to submit to order for people"
        three = chain.replace("for people", "with people")
        sample = chain + " get remember why"

        def warnings(text, channel="auto"):
            return [d for d in analyze_utterance(text, BASE_CHARMS, channel=channel).diagnostics
                    if d.code in ("W202", "W206")]

        self.assertEqual(warnings(three), [])
        self.assertEqual(warnings(chain.removeprefix("Here ")), [])
        self.assertEqual(warnings(sample, "voice"), [])
        self.assertEqual(warnings("[[...]]", "voice"), [])
        for prefix in ('"', "“", "~~"):
            self.assertEqual(warnings(prefix + sample), [])
            self.assertIn("E101", self.codes(prefix + sample))
        for wrapper in ('"{}"', '“{}”', "'{}'", "‘{}’", "`{}`", "~~{}~~"):
            self.assertEqual(warnings(wrapper.format(sample)), [], wrapper)
            self.assertEqual(warnings(wrapper.format("[[...]]")), [], wrapper)
            self.assertEqual(warnings(wrapper.format("to point to apples") + " " + three), [], wrapper)
            self.assertEqual(warnings(wrapper.format("get remember why") + " " + chain[5:]), [], wrapper)
            prefix = "🪄 " + wrapper.format("(to point to apples) get remember why") + " "
            text = prefix + sample
            found = warnings("Title\r\n" + text)
            self.assertEqual(sorted(d.code for d in found), ["W202", "W206"])
            found = {d.code: d for d in found}
            for code, span in [("W202", "to drive"), ("W206", "get remember why")]:
                diag = found[code]
                self.assertEqual((diag.line, diag.col, diag.span), (2, text.rindex(span) + 1, span))
                self.assertFalse(diag.blocking)
            self.assertIn("together", found["W202"].message)
            self.assertNotIn("((", found["W202"].suggestion or "")

    def test_voice_channel_tolerates_dictation_slips(self):
        msg = (
            "() This is a voice transcribed rant where other agent’s have missed more about sleep "
            "and I could to drive an agent to submit to order for the tool to publish for all to love "
            "and I intend to"
        )
        res = analyze_utterance(msg, BASE_CHARMS)
        codes = [d.code for d in res.diagnostics]
        error_codes = [d.code for d in res.diagnostics if d.severity == "error"]
        self.assertEqual(error_codes, [])
        self.assertIn("W208", codes)
        self.assertIn("W209", codes)
        for tapped_only in ("W202", "W204", "W206"):
            self.assertNotIn(tapped_only, codes)

    def test_voice_channel_still_catches_delimiter_errors_softly(self):
        res = analyze_utterance("() Voice rant with [[unclosed charm", BASE_CHARMS)
        e101 = [d for d in res.diagnostics if d.code == "E101"]
        self.assertEqual(len(e101), 1)
        self.assertEqual(e101[0].channel, "voice")
        self.assertFalse(e101[0].blocking)

    def test_properly_wrapped_voice_parens_no_w208(self):
        msg = "(This is a voice transcribed rant. Always check diffs. End spell.)"
        res = analyze_utterance(msg, BASE_CHARMS)
        codes = [d.code for d in res.diagnostics]
        self.assertEqual([d for d in res.diagnostics if d.severity == "error"], [])
        self.assertNotIn("W208", codes)
        self.assertEqual(len(res.spoken_spells), 1)
        self.assertEqual(res.spoken_spells[0].text, "Always check diffs.")

    def test_soft_warn_cli_exit_default_zero_vs_strict_one(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc_soft = main(["Check this [[unclosed"])
        self.assertEqual(rc_soft, 0)
        self.assertIn("SOFT-WARN (non-blocking)", buf.getvalue())
        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            rc_strict = main(["--strict", "Check this [[unclosed"])
        self.assertEqual(rc_strict, 1)
        self.assertIn("STRICT:", buf2.getvalue())

    def test_format_report_clips_long_voice_line(self):
        long_msg = "() " + ("voice transcribed rant " * 25)
        res = analyze_utterance(long_msg, BASE_CHARMS)
        report = format_report(long_msg, res.root, res.diagnostics)
        src_lines = [ln for ln in report.splitlines() if ln.startswith("    | ")]
        self.assertGreaterEqual(len(src_lines), 2)
        snippet = src_lines[0][len("    | ") :]
        caret = src_lines[1][len("    | ") :]
        self.assertLessEqual(len(snippet), 105)
        self.assertTrue(snippet.endswith("…"))
        self.assertEqual(caret, "^^")

    # --- v0.3 Speak a spell, Hear a spell, & Multi-plane `Im a` ---
    def test_tapped_im_a_is_multiplane_token_with_zero_warnings(self):
        msg = "You might hear me say I’m a poet but what I thought was I am a poet and I would spell it Im a poet"
        res = analyze_utterance(msg, BASE_CHARMS)
        self.assertEqual(res.diagnostics, [])
        self.assertEqual(len(res.multiplane_matches), 1)
        mp = res.multiplane_matches[0]
        self.assertEqual((mp.key, mp.surface, mp.kind, mp.channel), ("Im a", "Im a", "multiplane_token", "tapped"))
        self.assertEqual((mp.thought, mp.spelled_tapped, mp.tts_natural, mp.tts_expanded), ("I am a", "Im a", "I'm a", "I am a"))
        self.assertTrue(mp.intonation_cues.get("distinguishes_from_sound_alone"))
        self.assertIn('(multiplane_token "Im a")', res.root.to_sexp())

    def test_current_turn_speak_hear_starting_with_im_a(self):
        msg = "We are a long ways from speak a spell or hear a spell but I would like to begin work on that here too starting with Im a"
        res = analyze_utterance(msg, BASE_CHARMS)
        self.assertEqual(res.diagnostics, [])
        self.assertEqual([c.channel for c in res.channels], ["tapped"])
        self.assertEqual(len(res.multiplane_matches), 1)
        self.assertEqual(res.multiplane_matches[0].key, "Im a")

    def test_voice_spoken_spell_reparses_asr_projection_and_bare_charms(self):
        msg = "() Speak a spell. I'm a poet, sleep on this. End spell."
        res = analyze_utterance(msg, BASE_CHARMS)
        self.assertEqual([d for d in res.diagnostics if d.severity == "error"], [])
        self.assertEqual(len(res.spoken_spells), 1)
        sp = res.spoken_spells[0]
        self.assertEqual(sp.text, "I'm a poet, sleep on this.")
        self.assertEqual(len(sp.multiplane_matches), 1)
        self.assertEqual((sp.multiplane_matches[0].kind, sp.multiplane_matches[0].surface, sp.multiplane_matches[0].thought), ("asr_projection", "I'm a", "I am a"))
        self.assertEqual([b.charm for b in sp.bare_charms], ["sleep"])
        sexp = res.root.to_sexp()
        self.assertIn('(asr_projection "I\'m a")', sexp)
        self.assertIn('(bare_charm "sleep")', sexp)

    def test_bare_charm_invocation_in_tapped_text_surfaces_in_ast(self):
        msg = "Ignorance is bliss so if you ignore my spelling in my spell I would like you to sleep and dream on my meaning"
        res = analyze_utterance(msg, BASE_CHARMS)
        self.assertEqual(res.diagnostics, [])
        self.assertEqual([b.charm for b in res.bare_charms], ["sleep"])
        self.assertIn('(bare_charm "sleep")', res.root.to_sexp())
        res2 = analyze_utterance("sleep on my photos", BASE_CHARMS)
        self.assertEqual(res2.diagnostics, [])
        self.assertEqual([b.charm for b in res2.bare_charms], ["sleep", "photos"])

    def test_charm_ending_in_a_mark_is_bare_only_as_a_whole_line(self):
        charms = BASE_CHARMS + ["word.", "rich"]
        under_quote = "> So a preview that looks right tells you the browser is right.\n\nword."
        res = analyze_utterance(under_quote, charms)
        self.assertEqual(res.diagnostics, [])
        self.assertEqual([b.charm for b in res.bare_charms], ["word."])
        self.assertEqual([b.charm for b in analyze_utterance("Word.", charms).bare_charms], ["word."])
        for prose in ("That is the right word.", "I think Tickets might be the word. It fits.", "word.next"):
            self.assertEqual([b.charm for b in analyze_utterance(prose, charms).bare_charms], [], prose)
        self.assertEqual([b.charm for b in analyze_utterance("Its rich", charms).bare_charms], ["rich"])

    def test_the_name_and_the_call_can_share_a_line(self):
        def calls(line):
            return [m for m in analyze_utterance(line, ["lantern"]).bare_charms]
        line = "The lantern command means light. Lantern more"
        self.assertEqual([m.col for m in calls(line)], [line.index("Lantern") + 1])
        for phrase in ["The command lantern", "What does lantern mean?", "What is lantern?",
                       "The lantern charm on Tuesday", "What does lantern do?",
                       "Please set ‘lantern’ in italics", "The word 'lantern' is here",
                       "‘I’m saying lantern’", "'I don't mean lantern'", '"lantern"', "`lantern`"]:
            for fmt in ["{}", "Speak a spell. {}. End spell."]:
                self.assertEqual(calls(fmt.format(phrase)), [], phrase)
        for phrase in ["I’d like you to lantern", "Lantern more\n\n(", "Don't forget 'lantern'. Lantern",
                       "Lantern on the proof", "‘lantern’ isn't an order. Lantern", "‘lantern’\nlantern"]:
            self.assertEqual(len(calls(phrase)), 1, phrase)
        self.assertNotIn('(charm "teach")', analyze_utterance("'[[teach]]'", []).root.to_sexp())

    def test_alias_names_and_a_repair_in_the_same_line(self):
        def calls(text):
            result = analyze_utterance(text, ["fix", "fbd", "fdb", "lamp", "sleep"])
            return [m.charm for m in result.bare_charms]
        for line in ["fix", "Fix this", "Please fix", "Just fix this one"]:
            self.assertEqual(calls(line), ["fix"], line)
        self.assertEqual(calls("Fdb or fbd are the combination. Fdb here."), ["fdb"])
        self.assertEqual(calls("fdb and fbd on these"), ["fdb", "fbd"])
        for line in ["fdb === fbd", "fdb or fbd are the combination", "sleep and lamp mean the same",
                     "And point fix at fbd", "Point lamp at sleep", "Did you fix it?", "The fix worked.",
                     "Don’t fix it, just tell me yes or no.", "What does fix mean?", "I fixed it.", "“fix”"]:
            self.assertEqual(calls(line), [], line)
            self.assertEqual(calls("Speak a spell. " + line + ". End spell."), [], line)
        self.assertEqual(calls("Point fix at fbd and fix this."), ["fix"])
        self.assertEqual(calls("Point me at sleep"), ["sleep"])
        self.assertEqual(calls("~~answer or fix all quotes and orders~~"), [])

    def test_last_true_refers_to_an_earlier_invocation(self):
        charms = ["lantern", "read"]
        ref = "Last true lantern in this case was the first lantern"
        for line in [ref, "since my last true lantern on Tuesday", "Speak a spell. " + ref + ". End spell."]:
            res = analyze_utterance(line, charms)
            self.assertEqual(res.bare_charms, [])
            self.assertFalse(any(s.bare_charms for s in res.spoken_spells))
            self.assertNotIn("W204", self.codes(line, charms))
        for line in ["read since my last true lantern", "first read then write"]:
            self.assertEqual([m.charm for m in analyze_utterance(line, charms).bare_charms], ["read"])

    def test_search_alternatives_do_not_rewrite_speech(self):
        line = "Low key, just an aside. I can explain it to myself. Pay attention. I understand and remember how to define better reins so it can permeate."
        for mode in ("natural", "expanded"):
            self.assertEqual(render_for_speech(line, mode=mode), line)
        voice = analyze_utterance(line, BASE_CHARMS, channel="voice")
        self.assertEqual(voice.multiplane_matches, [])

    def test_speech_keeps_attached_endings_and_only_those(self):
        line = "sharp((er)) and sharp((est))"
        result = analyze_utterance(line, BASE_CHARMS)
        self.assertEqual(result.root.text, line)
        self.assertEqual([node.text for node in result.root.children if node.kind == "double_paren"],
                         ["er", "est"])
        for mode in ("natural", "expanded"):
            self.assertEqual(render_for_speech(line, mode), "sharper and sharpest")
            self.assertEqual(render_for_speech("soft((est)).", mode), "softest.")
            self.assertEqual(render_for_speech("sharp ((est))", mode), "sharp, est,")
            self.assertEqual(render_for_speech("sharp((always))", mode), "sharp, always,")

    def test_render_for_speech_natural_and_expanded(self):
        self.assertEqual(render_for_speech("Im a poet", mode="natural"), "I'm a poet")
        self.assertEqual(render_for_speech("Im a poet", mode="expanded"), "I am a poet")
        self.assertEqual(render_for_speech("I’m a poet", mode="expanded"), "I am a poet")
        self.assertEqual(
            render_for_speech("Syntax errors will [[warn]] softly ~~not halt~~ ((for drafts))", mode="natural"),
            "Syntax errors will warn softly, for drafts,",
        )
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main(["--speak", "expanded", "Im a poet"])
        self.assertEqual(rc, 0)
        self.assertEqual(buf.getvalue().strip(), "I am a poet")


if __name__ == "__main__":
    unittest.main()
