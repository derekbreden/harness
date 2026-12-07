"""Automated unit and integration tests for harness_press and craft-press."""

from __future__ import annotations

import json
import math
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

from harness_press import (
    CREAM_RGB,
    LULU_85X85_CW_30,
    LULU_85X85_CW_32,
    LULU_85X85_CW_40,
    LULU_9X7_PB_32,
    OgGlow,
    OgRule,
    OgTextItem,
    SPREAD_CSS_BASE,
    WebAssetConfig,
    build_book_web_assets,
    build_casewrap_cover_html,
    build_lulu_interior_html,
    build_og_card,
    build_reader_html,
    casewrap_data_uri,
    compile_pdf,
    compose_casewrap_image,
    diff_pdfs,
    erase_box,
    extend_bleed_edges,
    extend_ground_line,
    find_ground_y,
    get_spec,
    list_specs,
    lulu_casewrap_spec,
    lulu_perfect_bound_spec,
    normalize_paper,
    preflight_pdf,
    sample_ground_band,
    speech_bubble,
    style_text,
    uri,
)
from harness_press.diff import _image_delta_metrics
from harness_press.preflight import parse_pdffonts_output, parse_pdfimages_output

MODULE_ROOT = Path(__file__).resolve().parent.parent
CRAFT_PRESS_BIN = str(MODULE_ROOT / "craft-press")
PRESS_PYTHON_BIN = str(MODULE_ROOT / "press-python")
DEV_ROOT = Path.home() / "Developer"


class TestSpecs(unittest.TestCase):
    def test_named_specs_match_lulu_geometry(self) -> None:
        self.assertEqual(len(list_specs()), 4)

        cw32 = get_spec("lulu-8.5x8.5-cw-32")
        self.assertEqual(cw32, LULU_85X85_CW_32)
        self.assertAlmostEqual(cw32.interior_w_in, 8.75)
        self.assertAlmostEqual(cw32.interior_h_in, 8.75)
        self.assertAlmostEqual(cw32.spread_w_in, 17.25)
        self.assertAlmostEqual(cw32.spine_x_in, 8.625)
        self.assertAlmostEqual(cw32.spine_w_in, 0.25)
        self.assertAlmostEqual(cw32.cover_w_in, 19.0)
        self.assertAlmostEqual(cw32.cover_h_in, 10.25)
        self.assertEqual(cw32.spread_count, 15)
        self.assertEqual(cw32.reader_pages, 19)

        self.assertEqual(LULU_85X85_CW_40.pages, 40)
        self.assertEqual(LULU_85X85_CW_40.reader_pages, 23)
        self.assertAlmostEqual(LULU_85X85_CW_40.cover_w_in, 19.0)

        self.assertEqual(LULU_85X85_CW_30.pages, 30)
        self.assertEqual(LULU_85X85_CW_30.reader_pages, 18)
        self.assertAlmostEqual(LULU_85X85_CW_30.cover_w_in, 19.0)

        pb = get_spec("lulu-9x7-pb-32")
        self.assertEqual(pb, LULU_9X7_PB_32)
        self.assertAlmostEqual(pb.interior_w_in, 9.25)
        self.assertAlmostEqual(pb.interior_h_in, 7.25)
        self.assertAlmostEqual(pb.spine_w_in, (32.0 / 444.0) + 0.06, places=6)
        self.assertAlmostEqual(pb.cover_w_in, 18.382072, places=5)
        self.assertAlmostEqual(pb.cover_h_in, 7.25)

    def test_general_spec_formulas_and_validation(self) -> None:
        cw120 = lulu_casewrap_spec(6.0, 9.0, 120)
        self.assertAlmostEqual(cw120.spine_w_in, 0.50)
        self.assertAlmostEqual(cw120.cover_w_in, 2 * 6.0 + 0.50 + 1.75)
        self.assertAlmostEqual(cw120.cover_h_in, 9.0 + 1.75)

        pb100 = lulu_perfect_bound_spec(6.0, 9.0, 100, stock="50#")
        self.assertAlmostEqual(pb100.spine_w_in, 100 / 500.0 + 0.06, places=6)

        with self.assertRaises(ValueError):
            lulu_casewrap_spec(8.5, 8.5, 31)
        with self.assertRaises(ValueError):
            lulu_casewrap_spec(8.5, 8.5, 20)
        with self.assertRaises(ValueError):
            lulu_perfect_bound_spec(9.0, 7.0, 24)
        with self.assertRaises(ValueError):
            lulu_perfect_bound_spec(9.0, 7.0, 32, stock="999#")


class TestBubblesAndText(unittest.TestCase):
    def test_uri_single_and_two_arg(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "sample.txt")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write("ok")
            self.assertEqual(uri(p), f"file://{os.path.abspath(p)}")
            self.assertEqual(uri(td, "sample.txt"), f"file://{os.path.abspath(p)}")
            with self.assertRaises(FileNotFoundError):
                uri(td, "missing.txt")

    def test_style_text_escaping_italics_and_highlights(self) -> None:
        out = style_text(
            "What *do* I intend <now>?",
            highlight_words=("intend", "know"),
            highlight_class="kw",
        )
        self.assertEqual(
            out,
            'What <em>do</em> I <strong class="kw">intend</strong> &lt;now&gt;?',
        )
        # Substrings must not match word boundaries.
        self.assertNotIn("strong", style_text("unknown", highlight_words=("know",)))

    def test_speech_bubble_tails_and_exact_targeting(self) -> None:
        for direction in ("down-left", "down-right", "down-center", "left", "right", "none"):
            html = speech_bubble("Hi", "pip", 2.0, 1.5, tail=direction)
            self.assertIn("bubble-pip", html)
            self.assertIn("left:2.000in", html)
            if direction == "none":
                self.assertNotIn("<svg", html)
            else:
                self.assertIn("<svg", html)

        # Tall style with exact tail_x_in targeting matches polite-confessions formula.
        pc_html = speech_bubble(
            "From what I can see…",
            "agent",
            x_in=10.35,
            y_in=2.60,
            max_w_in=3.65,
            font_pt=19.5,
            tail_x_in=12.60,
            tail_style="tall",
        )
        expected_rel = 12.60 - 10.35 - 0.146
        self.assertIn(f"left:{expected_rel:.3f}in;", pc_html)
        self.assertIn('width="28" height="22"', pc_html)
        self.assertIn("M 5,2 L 14,20 L 23,2", pc_html)

        # Custom border, fill, and radius overrides.
        custom = speech_bubble(
            "Custom",
            "kit",
            1.0,
            1.0,
            border_color="#112233",
            fill_color="#FFFFFF",
            radius_pt=16,
            bold=True,
        )
        self.assertIn("border-color:#112233", custom)
        self.assertIn("background:#FFFFFF", custom)
        self.assertIn("border-radius:16pt", custom)
        self.assertIn("b-bold", custom)


class TestCasewrap(unittest.TestCase):
    def test_zero_pixel_parity_against_reference_algorithm(self) -> None:
        # Synthetic front cover artwork with distinct top/bottom/side gradients.
        src = Image.new("RGB", (600, 600))
        spx = src.load()
        for y in range(600):
            for x in range(600):
                spx[x, y] = (30 + (x // 6), 50 + (y // 6), 90 + ((x + y) // 16))

        c0, c1, c2 = (37, 51, 82), (49, 66, 102), (43, 57, 88)
        top_col = (42, 66, 104)
        bot_col = (55, 64, 79)

        composed = compose_casewrap_image(
            src,
            bg_stops=[(0.0, c0), (0.52, c1), (1.0, c2)],
            spec=LULU_85X85_CW_32,
            dpi=200,
            top_color=top_col,
            bottom_color=bot_col,
        )
        self.assertEqual(composed.size, (3800, 2050))

        # Exact reference implementation from shortbigwords/book-1.
        W, H = 3800, 2050
        ref = Image.new("RGB", (W, H))
        rpx = ref.load()
        mid_y = int(H * 0.52)
        for y in range(H):
            if y <= mid_y:
                t = y / max(1, mid_y)
                col = tuple(int(round(c0[i] * (1 - t) + c1[i] * t)) for i in range(3))
            else:
                t = (y - mid_y) / max(1, H - 1 - mid_y)
                col = tuple(int(round(c1[i] * (1 - t) + c2[i] * t)) for i in range(3))
            for x in range(W):
                rpx[x, y] = col

        front_sq = src.resize((1750, 1750), Image.Resampling.LANCZOS)
        front_tall = Image.new("RGB", (1750, H))
        front_tall.paste(front_sq, (0, 150))
        front_tall.paste(Image.new("RGB", (1750, 150), top_col), (0, 0))
        front_tall.paste(Image.new("RGB", (1750, 150), bot_col), (0, 1900))
        ft_px = front_tall.load()
        for dy in range(28):
            t = 0.5 - 0.5 * math.cos(math.pi * (dy / 27.0))
            yt, yb = 150 + dy, 1899 - dy
            for x in range(1750):
                rt, gt, bt = ft_px[x, yt]
                ft_px[x, yt] = (
                    int(round(top_col[0] * (1 - t) + rt * t)),
                    int(round(top_col[1] * (1 - t) + gt * t)),
                    int(round(top_col[2] * (1 - t) + bt * t)),
                )
                rb, gb, bb = ft_px[x, yb]
                ft_px[x, yb] = (
                    int(round(bot_col[0] * (1 - t) + rb * t)),
                    int(round(bot_col[1] * (1 - t) + gb * t)),
                    int(round(bot_col[2] * (1 - t) + bb * t)),
                )
        ref.paste(front_tall, (1925, 0))
        ref.paste(front_tall.crop((1625, 0, 1750, H)).transpose(Image.Transpose.FLIP_LEFT_RIGHT), (3675, 0))
        lm = front_tall.crop((0, 0, 160, H)).transpose(Image.Transpose.FLIP_LEFT_RIGHT).load()
        for dx in range(160):
            t = 0.5 - 0.5 * math.cos(math.pi * (dx / 159.0))
            x = 1925 - 160 + dx
            for y in range(H):
                r0, g0, b0 = rpx[x, y]
                r1, g1, b1 = lm[dx, y]
                rpx[x, y] = (
                    int(round(r0 * (1 - t) + r1 * t)),
                    int(round(g0 * (1 - t) + g1 * t)),
                    int(round(b0 * (1 - t) + b1 * t)),
                )

        max_d, mean_d, _ = _image_delta_metrics(composed, ref)
        self.assertEqual(max_d, 0)
        self.assertEqual(mean_d, 0.0)

    def test_casewrap_300_dpi_and_data_uri(self) -> None:
        src = Image.new("RGB", (300, 300), (40, 60, 100))
        img = compose_casewrap_image(
            src,
            bg_stops=[(0.0, (20, 30, 50)), (1.0, (30, 45, 70))],
            dpi=300,
        )
        self.assertEqual(img.size, (5700, 3075))
        data_uri = casewrap_data_uri(
            src,
            bg_stops=[(0.0, (20, 30, 50)), (1.0, (30, 45, 70))],
            dpi=100,
        )
        self.assertTrue(data_uri.startswith("data:image/jpeg;base64,"))


class TestPlates(unittest.TestCase):
    def test_normalize_paper_linf_snap_and_blend(self) -> None:
        im = Image.new("RGB", (60, 60), (242, 238, 230))  # Off-cream scan background
        px = im.load()
        # Slightly noisy near-paper pixel (L_inf distance 10 <= 15) -> snaps to exact CREAM_RGB.
        px[30, 30] = (232, 236, 228)
        # Transition pixel (L_inf distance 20 in (15, 30)) -> smoothly blended.
        px[35, 30] = (222, 238, 230)
        # Dark ink stroke (L_inf distance > 30) -> completely untouched.
        px[40, 30] = (35, 34, 32)

        norm = normalize_paper(im, target="#FAF6EE", sample_pt=(10, 10), lo=15, hi=30)
        npx = norm.load()
        self.assertEqual(npx[10, 10], CREAM_RGB)
        self.assertEqual(npx[30, 30], CREAM_RGB)
        self.assertNotEqual(npx[35, 30], CREAM_RGB)
        self.assertNotEqual(npx[35, 30], (222, 238, 230))
        self.assertEqual(npx[40, 30], (35, 34, 32))

    def test_ground_line_and_bleed_extension_helpers(self) -> None:
        raw = Image.new("RGB", (100, 100), CREAM_RGB)
        draw = ImageDraw.Draw(raw)
        draw.line([(0, 82), (99, 82)], fill=(35, 34, 32), width=2)
        draw.line([(50, 0), (50, 20)], fill=(180, 60, 40), width=3)

        self.assertIn(find_ground_y(raw), (81, 82, 83))
        canvas = Image.new("RGB", (160, 140), CREAM_RGB)
        canvas.paste(raw, (30, 20))
        extend_bleed_edges(canvas, raw, 30, 20, top=True, left=True, right=True, inset_px=4, band_px=4)
        # Vertical red rope at x = 30 + 50 = 80 must extend to y = 0.
        self.assertEqual(canvas.getpixel((80, 0)), (180, 60, 40))

        strip = sample_ground_band(raw, 82, 10, half_h=3)
        extend_ground_line(canvas, 102, strip, 0, 30, half_h=3)
        self.assertEqual(canvas.getpixel((5, 102)), (35, 34, 32))

        erased = erase_box(raw, (45, 0, 55, 25))
        self.assertEqual(erased.getpixel((50, 10)), CREAM_RGB)


class TestParsersAndSyntheticPipeline(unittest.TestCase):
    def test_parse_pdffonts_and_pdfimages(self) -> None:
        font_sample = (
            "name                                 type              encoding         emb sub uni object ID\n"
            "------------------------------------ ----------------- ---------------- --- --- --- ---------\n"
            "SVNTEJ+Lexend                        CID TrueType      Identity-H       yes yes yes     85  0\n"
            "Helvetica                            Type 1            Standard         no  no  no      99  0\n"
        )
        fonts = parse_pdffonts_output(font_sample)
        self.assertEqual(len(fonts), 2)
        self.assertTrue(fonts[0].embedded)
        self.assertEqual(fonts[0].base_name, "Lexend")
        self.assertFalse(fonts[1].embedded)
        self.assertEqual(fonts[1].base_name, "Helvetica")

        img_sample = (
            "page   num  type   width height color comp bpc  enc interp  object ID x-ppi y-ppi size ratio\n"
            "--------------------------------------------------------------------------------------------\n"
            "   1     0 image    1024  1024  rgb     3   8  jpeg   yes      123  0   117   117  342K  11%\n"
            "   4     5 smask     390   324  gray    1   8  image  yes      126  0   312   312 2453B 1.9%\n"
        )
        imgs = parse_pdfimages_output(img_sample)
        self.assertEqual(len(imgs), 2)
        self.assertEqual(imgs[0].kind, "image")
        self.assertEqual(imgs[0].x_ppi, 117.0)
        self.assertEqual(imgs[1].kind, "smask")

    def test_weasy_compile_web_assets_diff_and_preflight_defects(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            spec = lulu_casewrap_spec(8.5, 8.5, 24)
            # Build a compact 4-page interior (p1 + 1 spread + p4) and 6-page reader to test plumbing fast.
            shared = SPREAD_CSS_BASE + """
            .demo-box { position: absolute; left: 1.2in; top: 1.2in; width: 4in; height: 2in; background: #2F5D8C; }
            .demo-box-r { position: absolute; left: 10.0in; top: 1.2in; width: 4in; height: 2in; background: #B85233; }
            """
            front = '<div class="single-canvas" style="background:#253352;"><div class="demo-box"></div></div>'
            p1 = '<div class="single-canvas" style="background:#FAF6EE;"><div class="demo-box"></div></div>'
            sp1 = '<div class="spread-canvas" style="background:#FAF6EE;"><div class="demo-box"></div><div class="demo-box-r"></div></div>'
            last = '<div class="single-canvas" style="background:#FAF6EE;"><div class="demo-box"></div></div>'
            back = '<div class="single-canvas" style="background:#253352;"><div class="demo-box"></div></div>'

            reader_pdf = os.path.join(td, "reader.pdf")
            lulu_pdf = os.path.join(td, "lulu.pdf")
            cover_pdf = os.path.join(td, "cover.pdf")

            compile_pdf(
                build_reader_html(front, p1, [("sp1", sp1)], last, back, title="Demo Reader", shared_css=shared, spec=spec),
                reader_pdf,
            )
            compile_pdf(
                build_lulu_interior_html(p1, [("sp1", sp1)], last, title="Demo Lulu", shared_css=shared, spec=spec, expected_pages=4),
                lulu_pdf,
            )
            compile_pdf(
                build_casewrap_cover_html(back, front, title="Demo Cover", shared_css=shared, spec=spec, background="#253352"),
                cover_pdf,
            )

            # Web asset build + stale file cleanup verification.
            web_out = os.path.join(td, "web_assets")
            os.makedirs(os.path.join(web_out, "spreads"), exist_ok=True)
            stale_path = os.path.join(web_out, "spreads", "s99.webp")
            with open(stale_path, "wb") as fh:
                fh.write(b"stale")

            web_res = build_book_web_assets(
                reader_pdf,
                lulu_pdf,
                web_out,
                expected_spreads=5,
                expected_interior=4,
                config=WebAssetConfig(reader_dpi=72, lulu_dpi=72, panoramic_width=640, single_spread_width=320, page_size=(320, 320)),
            )
            self.assertEqual(web_res["spreads"], 5)
            self.assertEqual(web_res["pages"], 6)
            self.assertFalse(os.path.exists(stale_path))
            self.assertTrue(os.path.isfile(os.path.join(web_out, "pages", "p05.webp")))

            # OG card test (no text items needed when testing layout/dimensions without external fonts).
            og_path = os.path.join(td, "og.jpg")
            cover_img = Image.new("RGB", (400, 400), (45, 70, 110))
            build_og_card(
                cover_img,
                og_path,
                gradient_top=(28, 41, 68),
                gradient_bottom=(46, 64, 98),
                text_items=[],
                glows=[OgGlow((740, 60, 1180, 500), (242, 193, 78, 26))],
                rule=OgRule((72, 282), (164, 282), (242, 193, 78), width=3),
            )
            with Image.open(og_path) as og_im:
                self.assertEqual(og_im.size, (1200, 630))

            # Pixel diff: identical PDF == 0 delta.
            same = diff_pdfs(cover_pdf, cover_pdf, dpi=72)
            self.assertTrue(same.ok)
            self.assertEqual(same.max_delta, 0)
            self.assertEqual(same.mean_abs_delta, 0.0)

            # Pixel diff: 1-pixel modification is caught with exact delta.
            base_dir = os.path.join(td, "base_pngs")
            after_dir = os.path.join(td, "after_pngs")
            diffs_dir = os.path.join(td, "diffs")
            os.makedirs(base_dir)
            os.makedirs(after_dir)
            img_a = Image.new("RGB", (64, 64), (100, 120, 140))
            img_b = img_a.copy()
            img_b.putpixel((10, 10), (112, 120, 140))
            img_a.save(os.path.join(base_dir, "p01.png"))
            img_b.save(os.path.join(after_dir, "p01.png"))

            changed = diff_pdfs(base_dir, after_dir, max_delta=0, save_diffs_dir=diffs_dir)
            self.assertFalse(changed.ok)
            self.assertEqual(changed.max_delta, 12)
            self.assertGreater(changed.mean_abs_delta, 0.0)
            self.assertTrue(os.path.isfile(os.path.join(diffs_dir, "diff-p01.png")))

            # Preflight catches blank page + print link annotation + unbled white frame.
            defect_pdf = os.path.join(td, "defect.pdf")
            defect_html = """<!DOCTYPE html><html><head><style>
            @page { size: 8.75in 8.75in; margin: 0; }
            section { width: 8.75in; height: 8.75in; position: relative; page-break-after: always; }
            section:last-child { page-break-after: auto; }
            </style></head><body>
            <section style="background:#FFFFFF;">
              <div style="position:absolute; left:0.125in; top:0.125in; width:8.5in; height:8.5in; background:#253352;"></div>
              <a href="https://example.com" style="position:absolute; left:0.20in; top:0.20in; font-size:14pt; color:#FFFFFF;">EdgeLink</a>
            </section>
            <section></section>
            </body></html>"""
            compile_pdf(defect_html, defect_pdf)
            rep = preflight_pdf(defect_pdf, kind="interior", check_raster=True, raster_dpi=72)
            self.assertFalse(rep.ok)
            self.assertEqual(rep.blank_pages, [2])
            self.assertEqual(rep.link_annotations, 1)
            self.assertTrue(len(rep.margin_violations) >= 1)
            self.assertTrue(any("bleed" in w for w in rep.warnings))


class TestRealCommittedPdfs(unittest.TestCase):
    @unittest.skipUnless(
        (DEV_ROOT / "homesodamachine/hardware/install-guide/press/interior.pdf").exists(),
        "homesodamachine press PDFs not present",
    )
    def test_homesodamachine_rust_pdfs_pass_strict_preflight(self) -> None:
        interior = DEV_ROOT / "homesodamachine/hardware/install-guide/press/interior.pdf"
        cover = DEV_ROOT / "homesodamachine/hardware/install-guide/press/cover.pdf"

        rep_i = preflight_pdf(interior, spec=LULU_9X7_PB_32, check_raster=True)
        self.assertTrue(rep_i.passed(strict=True), f"errors={rep_i.errors} warnings={rep_i.warnings}")
        self.assertEqual(rep_i.page_count, 32)
        self.assertEqual(rep_i.link_annotations, 0)
        self.assertGreaterEqual(rep_i.min_image_ppi or 0.0, 300.0)

        rep_c = preflight_pdf(cover, spec=LULU_9X7_PB_32, check_raster=True)
        self.assertTrue(rep_c.passed(strict=True), f"errors={rep_c.errors} warnings={rep_c.warnings}")
        self.assertEqual(rep_c.page_count, 1)

    @unittest.skipUnless(
        (DEV_ROOT / "shortbigwords/docs/downloads/Short_Big_Words_Lulu_Interior.pdf").exists(),
        "shortbigwords PDFs not present",
    )
    def test_shortbigwords_pdfs_preflight_and_font_leak_detection(self) -> None:
        b1_int = DEV_ROOT / "shortbigwords/docs/downloads/Short_Big_Words_Lulu_Interior.pdf"
        b1_cov = DEV_ROOT / "shortbigwords/docs/downloads/Short_Big_Words_Cover.pdf"
        mo_int = DEV_ROOT / "shortbigwords/docs/downloads/Short_Big_Words_How_It_Was_Made_Lulu_Interior.pdf"

        rep_b1 = preflight_pdf(b1_int, spec=LULU_85X85_CW_32, allow_low_ppi=75.0, allow_margin_in=0.40)
        self.assertTrue(rep_b1.ok, rep_b1.errors)
        self.assertGreater(rep_b1.offpage_clipped_words, 100)

        rep_cov = preflight_pdf(b1_cov, spec=LULU_85X85_CW_32)
        self.assertTrue(rep_cov.ok, rep_cov.errors)

        if mo_int.exists():
            # Verifies system-font leak detection works on real WeasyPrint fallback fonts.
            rep_mo_raw = preflight_pdf(mo_int, spec=LULU_85X85_CW_40, allow_low_ppi=130.0)
            self.assertFalse(rep_mo_raw.ok)
            self.assertTrue(any("System font leak" in e for e in rep_mo_raw.errors))
            rep_mo_waived = preflight_pdf(
                mo_int,
                spec=LULU_85X85_CW_40,
                allow_low_ppi=130.0,
                allow_fonts=("Arial",),
            )
            self.assertTrue(rep_mo_waived.ok, rep_mo_waived.errors)

    @unittest.skipUnless(
        (DEV_ROOT / "polite-confessions/docs/downloads/Polite_Confessions_Lulu_Interior.pdf").exists(),
        "polite-confessions PDFs not present",
    )
    def test_polite_confessions_pdfs_preflight(self) -> None:
        pc_int = DEV_ROOT / "polite-confessions/docs/downloads/Polite_Confessions_Lulu_Interior.pdf"
        pc_cov = DEV_ROOT / "polite-confessions/docs/downloads/Polite_Confessions_Cover.pdf"

        rep_i = preflight_pdf(pc_int, spec=LULU_85X85_CW_30, allow_margin_in=0.30)
        self.assertTrue(rep_i.ok, rep_i.errors)
        self.assertEqual(rep_i.smask_count, 0)

        rep_c = preflight_pdf(pc_cov, spec=LULU_85X85_CW_30)
        self.assertTrue(rep_c.ok, rep_c.errors)

    def test_cli_entrypoints_and_skill_frontmatter(self) -> None:
        proc = subprocess.run([CRAFT_PRESS_BIN, "specs", "--json"], capture_output=True, text=True, check=True)
        specs = json.loads(proc.stdout)
        self.assertEqual(len(specs), 4)

        py_proc = subprocess.run(
            [PRESS_PYTHON_BIN, "-c", "import harness_press; print(len(harness_press.SPECS))"],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(py_proc.stdout.strip(), "4")

        skill_path = MODULE_ROOT / "SKILL.md"
        if skill_path.exists():
            text = skill_path.read_text(encoding="utf-8")
            self.assertTrue(text.startswith("---\n"))
            fm = text.split("---\n", 2)[1]
            desc_line = next(line for line in fm.splitlines() if line.startswith("description:"))
            desc = desc_line.split(":", 1)[1].strip().strip('"').strip("'")
            self.assertLessEqual(len(desc), 310)


if __name__ == "__main__":
    unittest.main()
