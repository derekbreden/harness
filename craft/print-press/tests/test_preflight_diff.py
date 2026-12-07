"""Mutation tests for craft-press preflight gates, waivers, CLI exit codes, and pixel diff.

Every fixture is generated here; nothing outside this module is read.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest

from PIL import Image

from harness_press import (
    SPREAD_CSS_BASE,
    build_lulu_interior_html,
    compile_pdf,
    diff_pdfs,
    lulu_casewrap_spec,
    preflight_pdf,
)
from harness_press.cli import main as cli_main
from harness_press.preflight import FontAudit, font_errors, format_preflight_summary

FONT_PATH = "/System/Library/Fonts/Supplemental/Georgia.ttf"
SPEC = lulu_casewrap_spec(8.5, 8.5, 24)
SPEC_ARGS = ("--trim-w", "8.5", "--trim-h", "8.5", "--pages", "24")
SAFE = '<div class="t" style="left:1.5in; top:1.5in;">Safe words</div>'
BLEED_PAGE = "@page { size: 8.5in 8.5in; bleed: 0.125in; margin: 0; }"

FIXTURES = ""
PDF: dict[str, str] = {}


def _css() -> str:
    return f"""
    @font-face {{ font-family: 'TestSerif'; src: url('file://{FONT_PATH}') format('truetype'); }}
    * {{ margin: 0; padding: 0; box-sizing: border-box; }}
    html, body {{ background: #FAF6EE; color: #141413; font-family: 'TestSerif'; }}
    section {{ position: relative; overflow: hidden; page-break-after: always; }}
    section:last-child {{ page-break-after: auto; }}
    .t {{ position: absolute; font-size: 18pt; line-height: 1; }}
    """


def _build(name: str, pages: list[str], *, w_in: float = 8.75, h_in: float = 8.75, page_css: str | None = None) -> str:
    page_rule = page_css or f"@page {{ size: {w_in:g}in {h_in:g}in; margin: 0; }}"
    body = "".join(f'<section style="width:{w_in:g}in;height:{h_in:g}in;">{inner}</section>' for inner in pages)
    path = os.path.join(FIXTURES, f"{name}.pdf")
    compile_pdf(
        f"<!DOCTYPE html><html><head><meta charset='utf-8'><style>{_css()}{page_rule}</style></head><body>{body}</body></html>",
        path,
    )
    PDF[name] = path
    return path


def _png(name: str, px: int, *, alpha: bool = False) -> str:
    im = Image.new("RGBA" if alpha else "RGB", (px, px))
    pix = im.load()
    for y in range(px):
        for x in range(px):
            shade = (x * 255 // px, y * 255 // px, 128)
            pix[x, y] = (*shade, 255 - (x * 200 // px)) if alpha else shade
    path = os.path.join(FIXTURES, name)
    im.save(path)
    return path


def _image_tag(path: str) -> str:
    return f'<img style="position:absolute;left:3in;top:3in;width:2in;height:2in;display:block" src="file://{path}"/>'


def _fill(color: str, *, inset_in: float = 0.0, size_in: float = 8.75) -> str:
    side = size_in - 2 * inset_in
    return f'<div style="position:absolute;left:{inset_in:g}in;top:{inset_in:g}in;width:{side:g}in;height:{side:g}in;background:{color}"></div>'


def _write_plain_pdf(name: str, *, font: str, pages: int, trimbox: bool) -> str:
    """Hand-written PDF whose base font is referenced but not embedded."""
    objs: list[str] = []

    def add(body: str) -> int:
        objs.append(body)
        return len(objs)

    descriptor_id = add(
        f"<< /Type /FontDescriptor /FontName /{font} /Flags 32 /FontBBox [0 -200 1000 800] "
        "/ItalicAngle 0 /Ascent 800 /Descent -200 /CapHeight 700 /StemV 80 >>"
    )
    font_id = add(
        f"<< /Type /Font /Subtype /Type1 /BaseFont /{font} /Encoding /WinAnsiEncoding "
        f"/FirstChar 32 /LastChar 126 /Widths [{' '.join(['500'] * 95)}] /FontDescriptor {descriptor_id} 0 R >>"
    )
    content = "BT /F1 18 Tf 150 400 Td (Plain text) Tj ET"
    content_id = add(f"<< /Length {len(content)} >>\nstream\n{content}\nendstream")
    pages_id = len(objs) + pages + 1
    trim = " /TrimBox [0 0 630 630]" if trimbox else ""
    kids = [
        add(
            f"<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 630 630]{trim} "
            f"/Resources << /Font << /F1 {font_id} 0 R >> >> /Contents {content_id} 0 R >>"
        )
        for _ in range(pages)
    ]
    add(f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] /Count {pages} >>")
    catalog_id = add(f"<< /Type /Catalog /Pages {pages_id} 0 R >>")

    out = b"%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n".encode() + b"0000000000 65535 f \n"
    out += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root {catalog_id} 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    path = os.path.join(FIXTURES, f"{name}.pdf")
    with open(path, "wb") as fh:
        fh.write(out)
    PDF[name] = path
    return path


def setUpModule() -> None:
    global FIXTURES
    if not os.path.exists(FONT_PATH):
        raise unittest.SkipTest(f"fixture font not found: {FONT_PATH}")
    FIXTURES = tempfile.mkdtemp(prefix="press_fixtures_")

    img300 = _png("img600.png", 600)
    img200 = _png("img400.png", 400)
    img100 = _png("img200.png", 200)
    img_alpha = _png("img_alpha.png", 600, alpha=True)

    # 24-page interiors checked against SPEC.
    _build("good24", [SAFE + (_image_tag(img300) if n == 3 else "") for n in range(1, 25)])
    _build("nobleed24", [SAFE] * 24, w_in=8.5, h_in=8.5)
    _build("pages22", [SAFE] * 22)
    _build("trim_ok24", [SAFE] * 24, w_in=8.5, h_in=8.5, page_css=BLEED_PAGE)
    _build("trim_bad24", [SAFE] * 24, w_in=8.4, h_in=8.4, page_css="@page { size: 8.4in 8.4in; bleed: 0.175in; margin: 0; }")

    # Short interiors for gates that do not depend on the spec.
    _build("ppi100", [SAFE + _image_tag(img100)])
    _build("ppi200", [SAFE + _image_tag(img200)])
    _build("smask", [SAFE + _image_tag(img_alpha)])
    _build("fallback", [SAFE + '<div class="t" style="left:1.5in;top:2.5in;font-family:\'NoSuchFamily\';">Fallback text</div>'])
    _build("margin_outer_p1", [SAFE + '<div class="t" style="right:0.325in; top:4in;">Edge</div>', SAFE])
    _build("margin_gutter_p2", [SAFE, SAFE + '<div class="t" style="right:0.325in; top:4in;">Gut</div>'])
    _build("image_in_margin", [SAFE + f'<img style="position:absolute;left:0.15in;top:0.15in;width:1in;height:1in" src="file://{img300}"/>'])
    _build("blank_p2", [SAFE, "", SAFE])
    _build("link", [SAFE + '<a class="t" href="https://example.com" style="left:1.5in;top:5in;color:#141413">linked</a>'])
    _build("bleedcss_right_040", [SAFE, SAFE + '<div class="t" style="right:0.40in; top:4in;">R40</div>'], w_in=8.5, h_in=8.5, page_css=BLEED_PAGE)
    _build("bleedcss_left_058", [SAFE, SAFE + '<div class="t" style="left:0.58in; top:4in;">L58</div>'], w_in=8.5, h_in=8.5, page_css=BLEED_PAGE)

    # Raster gates.
    _build("rim_dark", [_fill("#fff") + _fill("#253352", inset_in=0.125) + SAFE])
    _build("rim_cream", [_fill("#fff") + _fill("#FAF6EE", inset_in=0.125) + SAFE])
    _build("near_black", [_fill("rgb(5,5,5)") + '<div class="t" style="left:1.5in; top:1.5in; color:#fff">Night</div>'])
    _build("pure_black_half", [f'<div style="position:absolute;left:0;top:0;width:8.75in;height:4in;background:#000"></div>' + '<div class="t" style="left:1.5in; top:6in;">Day</div>'])

    # Covers (19 x 10.25 casewrap).
    cover_text = '<div class="t" style="left:{x}; top:{y}; color:#fff">Cover Title</div>'
    cover_bg = '<div style="position:absolute;left:0;top:0;width:19in;height:10.25in;background:#253352"></div>'
    _build("cover_good", [cover_bg + cover_text.format(x="11in", y="5in")], w_in=19.0, h_in=10.25)
    _build("cover_text_in_wrap", [cover_bg + cover_text.format(x="0.9in", y="0.9in")], w_in=19.0, h_in=10.25)
    _build("cover_narrow", [cover_bg + cover_text.format(x="11in", y="5in")], w_in=18.75, h_in=10.25)

    # Book built through harness_press whose last spread is empty: pages 22 and 23 are blank cream.
    page = '<div class="single-canvas"><div class="t" style="left:1.5in;top:1.5in">Words</div></div>'
    spread = (
        '<div class="spread-canvas"><div class="t" style="left:1.5in;top:1.5in">Left words</div>'
        '<div class="t" style="left:10in;top:1.5in">Right words</div></div>'
    )
    path = os.path.join(FIXTURES, "book_empty_spread.pdf")
    compile_pdf(
        build_lulu_interior_html(
            page, [spread] * 10 + ['<div class="spread-canvas"></div>'], page, title="t", shared_css=SPREAD_CSS_BASE + _css(), spec=SPEC
        ),
        path,
    )
    PDF["book_empty_spread"] = path

    _write_plain_pdf("unembedded", font="MyBrandSans", pages=1, trimbox=True)
    _write_plain_pdf("no_trimbox", font="MyBrandSans", pages=1, trimbox=False)

    # Three-page documents for diff.
    def diff_pages(mutate_page: int | None = None, extra: str = "") -> list[str]:
        return [
            f'<div class="t" style="left:1.5in; top:1.5in;">Page {n} body text</div>' + (extra if n == mutate_page else "")
            for n in (1, 2, 3)
        ]

    dot = '<div style="position:absolute;left:6in;top:6in;width:0.02in;height:0.02in;background:#000"></div>'
    _build("d_base", diff_pages())
    _build("d_same", diff_pages())
    _build("d_dot_p2", diff_pages(2, dot))
    _build("d_tint_p3", diff_pages(3, '<div style="position:absolute;left:6in;top:6in;width:0.5in;height:0.5in;background:#FAF6ED"></div>'))
    _build("d_four_pages", diff_pages() + [SAFE])
    _build("d_wider", diff_pages(), w_in=8.76)

    # Same opaque full-page art on top, different colour underneath it.
    art = f'<img style="position:absolute;left:0;top:0;width:8.75in;height:8.75in;display:block" src="file://{img300}"/>'
    _build("d_under_white", [_fill("#fff") + art])
    _build("d_under_navy", [_fill("#253352") + art])


def tearDownModule() -> None:
    if FIXTURES:
        shutil.rmtree(FIXTURES, ignore_errors=True)


def run_cli(*argv: object) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = cli_main([str(a) for a in argv])
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 1
    return code, out.getvalue(), err.getvalue()


def errors_matching(report, needle: str) -> list[str]:
    return [e for e in report.errors if needle in e]


class TestGeometryGates(unittest.TestCase):
    def test_good_interior_passes_strict_with_raster(self) -> None:
        rep = preflight_pdf(PDF["good24"], spec=SPEC, check_raster=True, expect_fonts=("TestSerif",))
        self.assertTrue(rep.passed(strict=True), f"errors={rep.errors} warnings={rep.warnings}")
        self.assertTrue(rep.geometry_checked)
        self.assertEqual(rep.kind, "interior")
        self.assertEqual(rep.min_image_ppi, 300.0)
        self.assertTrue(format_preflight_summary(rep, strict=True).startswith("[PASS] good24.pdf"))

    def test_page_size_without_bleed_fails_every_page(self) -> None:
        rep = preflight_pdf(PDF["nobleed24"], spec=SPEC)
        self.assertFalse(rep.ok)
        self.assertEqual(len(errors_matching(rep, "MediaBox")), 24)

    def test_page_count_mismatch_fails(self) -> None:
        rep = preflight_pdf(PDF["pages22"], spec=SPEC)
        self.assertEqual(errors_matching(rep, "Page count mismatch"), ["Page count mismatch: got 22, expected 24 (lulu-8.5x8.5-cw-24 interior)"])

    def test_trimbox_is_checked_when_present(self) -> None:
        ok = preflight_pdf(PDF["trim_ok24"], spec=SPEC)
        self.assertTrue(ok.ok, ok.errors)
        self.assertEqual(ok.trim_source, "trimbox")
        self.assertEqual(ok.trimbox_in, (8.5, 8.5))

        bad = preflight_pdf(PDF["trim_bad24"], spec=SPEC)
        self.assertEqual(len(errors_matching(bad, "TrimBox 8.4000")), 24)

        assumed = preflight_pdf(PDF["good24"], spec=SPEC)
        self.assertEqual(assumed.trim_source, "assumed")
        self.assertIn('Trim: assumed 0.125" inside MediaBox', format_preflight_summary(assumed))

    def test_without_a_spec_the_result_says_geometry_was_not_checked(self) -> None:
        rep = preflight_pdf(PDF["nobleed24"])
        self.assertTrue(rep.ok)
        self.assertFalse(rep.geometry_checked)
        self.assertTrue(format_preflight_summary(rep).startswith("[PASS, geometry not checked (no spec)]"))

    def test_cover_geometry(self) -> None:
        good = preflight_pdf(PDF["cover_good"], spec=SPEC, expect_fonts=("TestSerif",))
        self.assertEqual(good.kind, "cover")
        self.assertTrue(good.ok, good.errors)
        narrow = preflight_pdf(PDF["cover_narrow"], spec=SPEC, kind="cover")
        self.assertEqual(len(errors_matching(narrow, "MediaBox 18.7500")), 1)


class TestFontGates(unittest.TestCase):
    def test_unembedded_font_fails(self) -> None:
        rep = preflight_pdf(PDF["unembedded"], kind="interior")
        self.assertEqual(errors_matching(rep, "Unembedded font"), ["Unembedded font: MyBrandSans (Type 1)"])

    def test_pdf_without_trimbox_is_audited_not_crashed(self) -> None:
        rep = preflight_pdf(PDF["no_trimbox"], kind="interior")
        self.assertEqual(rep.trim_source, "assumed")
        self.assertEqual(len(errors_matching(rep, "Unembedded font")), 1)
        self.assertAlmostEqual(rep.min_margins_in["left"], 150 / 72 - 0.125, places=3)

    def test_expected_families_make_any_fallback_an_error(self) -> None:
        rep = preflight_pdf(PDF["fallback"], kind="interior", expect_fonts=("TestSerif",))
        unexpected = errors_matching(rep, "Unexpected font")
        self.assertEqual(len(unexpected), 1, rep.errors)
        self.assertEqual(rep.font_check, "expect-list")
        self.assertIn("checked against the expected families", format_preflight_summary(rep))

        fallback_name = next(f.base_name for f in rep.fonts if not f.base_name.startswith("TestSerif"))
        waived = preflight_pdf(PDF["fallback"], kind="interior", expect_fonts=("TestSerif",), allow_fonts=(fallback_name,))
        self.assertTrue(waived.ok, waived.errors)
        self.assertIn(f"font check skipped for names containing: {fallback_name}", waived.waivers)

        declared = preflight_pdf(PDF["good24"], spec=SPEC, expect_fonts=("TestSerif",))
        self.assertTrue(declared.ok, declared.errors)

    def test_without_expected_families_the_output_says_denylist_heuristic(self) -> None:
        rep = preflight_pdf(PDF["good24"], spec=SPEC)
        self.assertEqual(rep.font_check, "denylist")
        self.assertIn("fallback check is a denylist heuristic", format_preflight_summary(rep))

    def test_denylist_matches_the_names_pdffonts_prints(self) -> None:
        def font(name: str, embedded: bool = True) -> FontAudit:
            return FontAudit(name, name.split("+")[-1], "CID TrueType", "Identity-H", embedded, True, True)

        system_faces = [
            "GUYZZF+Verdana",
            "ZRDQJE+Hiragino-Sans",
            "JQOHTU+Hiragino-Sans-Semi-Bold",
            "LIPTYH+Apple-Color-Emoji",
            "ABCDEF+Apple-SD-Gothic-Neo",
            "ABCDEF+Apple-Symbols",
            "NKSLWV+Arial-Unicode-MS-Bold",
            "ABCDEF+Times-New-Roman",
            "ABCDEF+Andale-Mono",
            "ABCDEF+Tahoma",
            "ABCDEF+Zapfino-Italic",
            "ABCDEF+Impact-Condensed",
            "Helvetica",
        ]
        for name in system_faces:
            self.assertEqual(len(font_errors([font(name)])), 1, name)
        for name in ("SVNTEJ+Lexend", "ABCDEF+Literata-Bold-Italic", "AAAAAA+Plex-Semibold", "KTPBXU+JetBrains-Mono"):
            self.assertEqual(font_errors([font(name)]), [], name)

        self.assertEqual(font_errors([font("ABCDEF+Arial-Unicode-MS")], allow_fonts=("Arial Unicode",)), [])
        self.assertEqual(
            font_errors([font("ABCDEF+JetBrains-Mono-Bold"), font("ABCDEF+Lexend-Medium-Oblique")], expect_fonts=("JetBrains Mono", "Lexend")),
            [],
        )
        mixed = font_errors([font("ABCDEF+Lexend"), font("ABCDEF+Georgia")], expect_fonts=("Lexend",))
        self.assertEqual(mixed, ["Unexpected font: ABCDEF+Georgia (expected families: Lexend)"])
        self.assertEqual(
            font_errors([font("Helvetica", embedded=False)], allow_fonts=("Helvetica",)),
            ["Unembedded font: Helvetica (CID TrueType)"],
        )


class TestImageGates(unittest.TestCase):
    def test_low_ppi_is_an_error_and_the_waiver_is_reported(self) -> None:
        rep = preflight_pdf(PDF["ppi100"], kind="interior")
        self.assertEqual(len(errors_matching(rep, "Low-resolution raster image(s): min 100.0 PPI < 150 PPI")), 1)

        waived = preflight_pdf(PDF["ppi100"], kind="interior", allow_low_ppi=90)
        self.assertTrue(waived.passed(strict=True), f"{waived.errors} {waived.warnings}")
        self.assertIn("  WAIVED: image PPI floor lowered to 90", format_preflight_summary(waived))

        still_low = preflight_pdf(PDF["ppi100"], kind="interior", allow_low_ppi=120)
        self.assertFalse(still_low.ok)

    def test_ppi_between_150_and_300_warns_and_fails_only_when_strict(self) -> None:
        rep = preflight_pdf(PDF["ppi200"], kind="interior")
        self.assertTrue(rep.passed())
        self.assertFalse(rep.passed(strict=True))
        self.assertEqual(len([w for w in rep.warnings if "below 300 PPI" in w]), 1)

    def test_smask_warning_and_waiver(self) -> None:
        rep = preflight_pdf(PDF["smask"], kind="interior")
        self.assertEqual(rep.smask_count, 1)
        self.assertEqual(len([w for w in rep.warnings if "SMask" in w]), 1)
        waived = preflight_pdf(PDF["smask"], kind="interior", allow_smask=True)
        self.assertEqual([w for w in waived.warnings if "SMask" in w], [])


class TestMarginBlankAndLinkGates(unittest.TestCase):
    def test_outer_and_gutter_violations_name_the_right_edge(self) -> None:
        outer = preflight_pdf(PDF["margin_outer_p1"], kind="interior")
        self.assertEqual([(v.page, v.edge) for v in outer.margin_violations], [(1, "right")])
        self.assertAlmostEqual(outer.margin_violations[0].margin_in, 0.20, places=2)

        gutter = preflight_pdf(PDF["margin_gutter_p2"], kind="interior")
        self.assertEqual([(v.page, v.edge) for v in gutter.margin_violations], [(2, "gutter")])

    def test_margin_waivers(self) -> None:
        self.assertTrue(preflight_pdf(PDF["margin_outer_p1"], kind="interior", allow_margin_in=0.15).ok)
        self.assertFalse(preflight_pdf(PDF["margin_outer_p1"], kind="interior", allow_gutter_in=0.15).ok)
        self.assertTrue(preflight_pdf(PDF["margin_gutter_p2"], kind="interior", allow_gutter_in=0.15).ok)
        self.assertFalse(preflight_pdf(PDF["margin_gutter_p2"], kind="interior", allow_margin_in=0.25).ok)

    def test_margins_are_measured_from_the_trimbox_under_css_bleed(self) -> None:
        tight = preflight_pdf(PDF["bleedcss_right_040"], kind="interior")
        self.assertEqual([(v.page, v.edge) for v in tight.margin_violations], [(2, "gutter")])
        self.assertAlmostEqual(tight.margin_violations[0].margin_in, 0.40, places=2)

        safe = preflight_pdf(PDF["bleedcss_left_058"], kind="interior")
        self.assertTrue(safe.ok, safe.errors)
        self.assertAlmostEqual(safe.min_margins_in["left"], 0.58, places=2)

    def test_cover_text_inside_the_wrap_fails(self) -> None:
        rep = preflight_pdf(PDF["cover_text_in_wrap"], spec=SPEC)
        self.assertEqual(rep.kind, "cover")
        self.assertEqual(len(errors_matching(rep, "text safety-margin violation")), 1)

    def test_only_text_is_measured_against_the_safety_margin(self) -> None:
        rep = preflight_pdf(PDF["image_in_margin"], kind="interior")
        self.assertEqual(rep.margin_violations, [])

    def test_page_with_only_a_paper_fill_is_blank(self) -> None:
        rep = preflight_pdf(PDF["blank_p2"], kind="interior")
        self.assertEqual(rep.blank_pages, [2])
        self.assertEqual(errors_matching(rep, "Blank page"), ["Blank page(s) detected: [2]"])
        self.assertTrue(preflight_pdf(PDF["blank_p2"], kind="interior", allow_blank_pages=True).ok)

    def test_empty_spread_in_a_harness_press_book_is_blank(self) -> None:
        rep = preflight_pdf(PDF["book_empty_spread"], spec=SPEC)
        self.assertEqual(rep.blank_pages, [22, 23])

    def test_links_fail_print_pdfs_and_warn_on_readers(self) -> None:
        rep = preflight_pdf(PDF["link"], kind="interior")
        self.assertEqual(len(errors_matching(rep, "link annotation")), 1)
        reader = preflight_pdf(PDF["link"], kind="reader")
        self.assertEqual(errors_matching(reader, "link annotation"), [])
        self.assertEqual(len([w for w in reader.warnings if "link annotation" in w]), 1)


class TestRasterGates(unittest.TestCase):
    def test_raster_gates_run_only_on_request(self) -> None:
        rep = preflight_pdf(PDF["rim_dark"], kind="interior")
        self.assertFalse(rep.raster_checked)
        self.assertEqual(rep.warnings, [])
        self.assertIn("Raster: not run", format_preflight_summary(rep))

    def test_white_rim_warns_beside_dark_and_light_art(self) -> None:
        for name in ("rim_dark", "rim_cream"):
            rep = preflight_pdf(PDF[name], kind="interior", check_raster=True)
            self.assertEqual(len([w for w in rep.warnings if "bleed rim looks unbled" in w]), 4, name)
            self.assertTrue(rep.passed(), name)
            self.assertFalse(rep.passed(strict=True), name)

        bled = preflight_pdf(PDF["good24"], spec=SPEC, check_raster=True)
        self.assertEqual([w for w in bled.warnings if "bleed" in w], [])

    def test_near_black_coverage_counts_near_black_as_well_as_black(self) -> None:
        for name, floor in (("near_black", 95.0), ("pure_black_half", 40.0)):
            rep = preflight_pdf(PDF[name], kind="interior", check_raster=True)
            self.assertGreater(rep.raster_pages[0].near_black_pct, floor, name)
            self.assertEqual(len([w for w in rep.warnings if "near-black coverage" in w]), 1, name)
        light = preflight_pdf(PDF["rim_cream"], kind="interior", check_raster=True)
        self.assertLess(light.raster_pages[0].near_black_pct, 1.0)

    def test_no_output_calls_the_coverage_figure_tac(self) -> None:
        rep = preflight_pdf(PDF["near_black"], kind="interior", check_raster=True)
        data = rep.to_dict()
        reported = [format_preflight_summary(rep), *data["warnings"], *data, *data["raster_pages"][0]]
        self.assertNotIn("tac", "\n".join(reported).lower())


class TestPreflightCli(unittest.TestCase):
    def test_exit_codes_for_pass_fail_and_strict(self) -> None:
        self.assertEqual(run_cli("preflight", PDF["good24"], *SPEC_ARGS)[0], 0)
        self.assertEqual(run_cli("preflight", PDF["nobleed24"], *SPEC_ARGS)[0], 1)
        self.assertEqual(run_cli("preflight", PDF["pages22"], *SPEC_ARGS)[0], 1)
        self.assertEqual(run_cli("preflight", PDF["ppi200"], "--kind", "interior")[0], 0)
        self.assertEqual(run_cli("preflight", PDF["ppi200"], "--kind", "interior", "--strict")[0], 1)
        self.assertEqual(run_cli("preflight", PDF["rim_cream"], "--kind", "interior", "--check-raster")[0], 0)
        self.assertEqual(run_cli("preflight", PDF["rim_cream"], "--kind", "interior", "--check-raster", "--strict")[0], 1)

    def test_usage_errors_are_one_line_with_exit_2(self) -> None:
        cases = {
            "missing --pages": ("preflight", PDF["nobleed24"], "--trim-w", "8.5", "--trim-h", "8.5"),
            "unknown spec 'lulu-nope'; known specs: lulu-8.5x8.5-cw-30": ("preflight", PDF["good24"], "--spec", "lulu-nope"),
            "not both": ("preflight", PDF["good24"], "--spec", "lulu-8.5x8.5-cw-32", "--pages", "32"),
            "PDF not found": ("preflight", os.path.join(FIXTURES, "absent.pdf")),
            "no published Lulu pages-per-inch figure for stock '50#'": (
                "preflight", PDF["good24"], "--trim-w", "9", "--trim-h", "7", "--pages", "32", "--binding", "perfect-bound", "--stock", "50#",
            ),
        }
        for expected, argv in cases.items():
            code, out, err = run_cli(*argv)
            self.assertEqual(code, 2, expected)
            self.assertEqual(out, "", expected)
            self.assertEqual(len(err.strip().splitlines()), 1, err)
            self.assertIn(expected, err)

    def test_json_ok_follows_strict(self) -> None:
        code, out, _ = run_cli("preflight", PDF["ppi200"], "--kind", "interior", "--json")
        self.assertEqual((code, json.loads(out)["ok"]), (0, True))
        code, out, _ = run_cli("preflight", PDF["ppi200"], "--kind", "interior", "--json", "--strict")
        data = json.loads(out)
        self.assertEqual((code, data["ok"], data["strict"]), (1, False, True))
        self.assertFalse(data["geometry_checked"])

    def test_each_waiver_flag_turns_its_failure_into_a_reported_pass(self) -> None:
        fallback_name = next(
            f.base_name for f in preflight_pdf(PDF["fallback"], kind="interior").fonts if not f.base_name.startswith("TestSerif")
        )
        cases = [
            ("ppi100", (), ("--allow-low-ppi", "90"), "image PPI floor lowered to 90"),
            ("margin_outer_p1", (), ("--allow-margin-in", "0.15"), 'text safety margin lowered to 0.15"'),
            ("margin_gutter_p2", (), ("--allow-gutter-in", "0.15"), 'gutter text margin lowered to 0.15"'),
            (
                "fallback",
                ("--expect-font", "TestSerif"),
                ("--allow-font", fallback_name),
                f"font check skipped for names containing: {fallback_name}",
            ),
            ("smask", ("--strict",), ("--allow-smask",), "SMask transparency warning suppressed"),
            ("blank_p2", (), ("--allow-blank-pages",), "blank pages allowed"),
        ]
        for name, base_flags, waiver_flags, waiver in cases:
            self.assertEqual(run_cli("preflight", PDF[name], "--kind", "interior", *base_flags)[0], 1, name)
            code, out, _ = run_cli("preflight", PDF[name], "--kind", "interior", *base_flags, *waiver_flags)
            self.assertEqual(code, 0, f"{name}: {out}")
            self.assertIn(f"  WAIVED: {waiver}", out)

    def test_expect_font_flag(self) -> None:
        code, out, _ = run_cli("preflight", PDF["fallback"], "--kind", "interior", "--expect-font", "TestSerif")
        self.assertEqual(code, 1)
        self.assertIn("ERROR: Unexpected font:", out)
        self.assertEqual(run_cli("preflight", PDF["good24"], *SPEC_ARGS, "--expect-font", "TestSerif", "--strict")[0], 0)


class TestDiff(unittest.TestCase):
    def test_identical_and_rebuilt_documents_have_zero_delta(self) -> None:
        for after in ("d_base", "d_same"):
            rep = diff_pdfs(PDF["d_base"], PDF[after], dpi=72)
            self.assertTrue(rep.ok, rep.errors)
            self.assertEqual((rep.max_delta, rep.mean_abs_delta, rep.baseline_pages), (0, 0.0, 3))

    def test_change_on_one_page_of_a_multi_page_pdf_is_located(self) -> None:
        diffs_dir = os.path.join(FIXTURES, "diffs")
        rep = diff_pdfs(PDF["d_base"], PDF["d_dot_p2"], save_diffs_dir=diffs_dir)
        self.assertFalse(rep.ok)
        self.assertEqual([p.page for p in rep.pages if p.max_delta > 0], [2])
        self.assertEqual(len(rep.errors), 1)
        self.assertTrue(rep.errors[0].startswith("Page 2 pixel delta"))
        self.assertEqual(sorted(os.listdir(diffs_dir)), ["diff-p02.png"])

    def test_one_level_colour_shift_fails_at_zero_tolerance_only(self) -> None:
        rep = diff_pdfs(PDF["d_base"], PDF["d_tint_p3"])
        self.assertFalse(rep.ok)
        self.assertEqual(rep.max_delta, 1)
        self.assertTrue(diff_pdfs(PDF["d_base"], PDF["d_tint_p3"], max_delta=1).ok)

    def test_default_dpi_gives_whole_pixel_pages_with_no_half_covered_edge(self) -> None:
        rep = diff_pdfs(PDF["d_under_white"], PDF["d_under_navy"])
        self.assertEqual(rep.dpi, 144)
        self.assertEqual((rep.pages[0].width, rep.pages[0].height), (1260, 1260))
        self.assertTrue(rep.ok, rep.errors)
        self.assertEqual(rep.max_delta, 0)

    def test_page_count_and_page_size_mismatch_fail(self) -> None:
        extra = diff_pdfs(PDF["d_base"], PDF["d_four_pages"], dpi=72)
        self.assertFalse(extra.ok)
        self.assertIn("Page count mismatch: baseline=3, after=4", extra.errors)

        wider = diff_pdfs(PDF["d_base"], PDF["d_wider"])
        self.assertFalse(wider.ok)
        self.assertEqual([p.size_mismatch for p in wider.pages], [True, True, True])

    def test_png_directories_compare_pixel_for_pixel(self) -> None:
        base_dir = os.path.join(FIXTURES, "base_pngs")
        after_dir = os.path.join(FIXTURES, "after_pngs")
        os.makedirs(base_dir)
        os.makedirs(after_dir)
        img_a = Image.new("RGB", (64, 64), (100, 120, 140))
        img_b = img_a.copy()
        img_b.putpixel((10, 10), (112, 120, 140))
        img_a.save(os.path.join(base_dir, "p01.png"))
        img_b.save(os.path.join(after_dir, "p01.png"))

        changed = diff_pdfs(base_dir, after_dir, max_delta=0)
        self.assertFalse(changed.ok)
        self.assertEqual(changed.max_delta, 12)
        self.assertGreater(changed.mean_abs_delta, 0.0)

    def test_cli_exit_codes(self) -> None:
        self.assertEqual(run_cli("diff", PDF["d_base"], PDF["d_same"], "--dpi", "72")[0], 0)
        code, out, _ = run_cli("diff", PDF["d_base"], PDF["d_dot_p2"])
        self.assertEqual(code, 1)
        self.assertIn("DIFF p.02", out)
        self.assertEqual(run_cli("diff", PDF["d_base"], PDF["d_tint_p3"])[0], 1)
        self.assertEqual(run_cli("diff", PDF["d_base"], PDF["d_tint_p3"], "--max-delta", "1")[0], 0)
        code, out, _ = run_cli("diff", PDF["d_base"], PDF["d_four_pages"], "--dpi", "72", "--json")
        self.assertEqual((code, json.loads(out)["ok"]), (1, False))


if __name__ == "__main__":
    unittest.main()
