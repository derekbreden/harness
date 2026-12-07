"""Tests for harness_press layout helpers: specs, bubbles, casewrap, plates, web assets, runtime."""

from __future__ import annotations

import json
import math
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image, ImageDraw

from harness_press import (
    CREAM_RGB,
    LULU_85X85_CW_30,
    LULU_85X85_CW_32,
    LULU_85X85_CW_40,
    LULU_9X7_PB_32,
    OgGlow,
    OgRule,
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
    erase_box,
    extend_bleed_edges,
    extend_ground_line,
    find_ground_y,
    get_spec,
    list_specs,
    lulu_casewrap_spec,
    lulu_perfect_bound_spec,
    normalize_paper,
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

    def test_casewrap_spine_matches_lulu_published_table(self) -> None:
        # (first page count, last page count, spine inches) from Lulu's "How is spine width calculated?".
        lulu_rows = [
            (24, 84, 0.25),
            (86, 140, 0.5),
            (142, 168, 0.625),
            (170, 194, 0.6875),
            (196, 222, 0.75),
            (224, 250, 0.8125),
            (252, 278, 0.875),
            (280, 306, 0.9375),
            (308, 334, 1.0),
            (336, 360, 1.0625),
            (362, 388, 1.125),
            (390, 416, 1.1875),
            (418, 444, 1.25),
            (446, 472, 1.3125),
            (474, 500, 1.375),
            (502, 528, 1.4375),
            (530, 556, 1.5),
            (558, 582, 1.5625),
            (584, 610, 1.625),
            (612, 638, 1.6875),
            (640, 666, 1.75),
            (668, 694, 1.8125),
            (696, 722, 1.875),
            (724, 750, 1.9375),
            (752, 778, 2.0),
            (780, 800, 2.0625),
        ]
        for first, last, spine in lulu_rows:
            for pages in (first, last):
                self.assertAlmostEqual(
                    lulu_casewrap_spec(6.0, 9.0, pages).spine_w_in, spine, msg=f"{pages} pages"
                )
        with self.assertRaises(ValueError):
            lulu_casewrap_spec(6.0, 9.0, 802)

    def test_general_spec_formulas_and_validation(self) -> None:
        cw120 = lulu_casewrap_spec(6.0, 9.0, 120)
        self.assertAlmostEqual(cw120.spine_w_in, 0.50)
        self.assertAlmostEqual(cw120.cover_w_in, 2 * 6.0 + 0.50 + 1.75)
        self.assertAlmostEqual(cw120.cover_h_in, 9.0 + 1.75)

        for stock in ("60#", "60#-cream", "80#", "80#-coated"):
            self.assertAlmostEqual(
                lulu_perfect_bound_spec(6.0, 9.0, 100, stock=stock).spine_w_in, 100 / 444.0 + 0.06, places=6
            )
        self.assertAlmostEqual(
            lulu_perfect_bound_spec(6.0, 9.0, 100, stock="magazine").spine_w_in, 100 / 460.0 + 0.06, places=6
        )
        self.assertAlmostEqual(
            lulu_perfect_bound_spec(6.0, 9.0, 100, stock="other", ppi=400.0).spine_w_in, 100 / 400.0 + 0.06, places=6
        )

        with self.assertRaises(ValueError):
            lulu_casewrap_spec(8.5, 8.5, 31)
        with self.assertRaises(ValueError):
            lulu_casewrap_spec(8.5, 8.5, 20)
        with self.assertRaises(ValueError):
            lulu_perfect_bound_spec(9.0, 7.0, 24)
        for unpublished in ("50#", "70#", "100#", "999#"):
            with self.assertRaisesRegex(ValueError, "no published Lulu"):
                lulu_perfect_bound_spec(9.0, 7.0, 32, stock=unpublished)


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
        self.assertEqual(
            style_text("I *know* what you Intend", highlight_words=("know", "intend")),
            'I <em><strong class="sbw-word">know</strong></em> what you <strong class="sbw-word">Intend</strong>',
        )

    def test_style_text_never_rewrites_its_own_markup(self) -> None:
        strong = '<strong class="sbw-word">{}</strong>'
        self.assertEqual(
            style_text("A big word", highlight_words=("big", "word")),
            f"A {strong.format('big')} {strong.format('word')}",
        )
        self.assertEqual(
            style_text("Take the class to a strong word", highlight_words=("word", "class", "strong")),
            f"Take the {strong.format('class')} to a {strong.format('strong')} {strong.format('word')}",
        )
        self.assertEqual(
            style_text("*them* and em", highlight_words=("em",)),
            f"<em>them</em> and {strong.format('em')}",
        )
        self.assertEqual(
            style_text("AT&T amp test", highlight_words=("amp",)),
            f"AT&amp;T {strong.format('amp')} test",
        )
        self.assertEqual(
            style_text("less < than lt", highlight_words=("lt",)),
            f"less &lt; than {strong.format('lt')}",
        )
        self.assertEqual(
            style_text("Ask R&D now", highlight_words=("R&D",)),
            f"Ask {strong.format('R&amp;D')} now",
        )
        self.assertEqual(
            style_text("*do* it", highlight_words=("do",), italic_markdown=False),
            f"*{strong.format('do')}* it",
        )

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


class TestParsers(unittest.TestCase):
    def test_parse_pdffonts(self) -> None:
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

    def test_parse_pdfimages_with_and_without_size_columns(self) -> None:
        img_sample = (
            "page   num  type   width height color comp bpc  enc interp  object ID x-ppi y-ppi size ratio\n"
            "--------------------------------------------------------------------------------------------\n"
            "   1     0 image    1024  1024  rgb     3   8  jpeg   yes      123  0   117   118  342K  11%\n"
            "   4     5 smask     390   324  gray    1   8  image  yes      126  0   312   312 2453B 1.9%\n"
        )
        imgs = parse_pdfimages_output(img_sample)
        self.assertEqual(len(imgs), 2)
        self.assertEqual(imgs[0].kind, "image")
        self.assertEqual((imgs[0].x_ppi, imgs[0].y_ppi), (117.0, 118.0))
        self.assertEqual(imgs[1].kind, "smask")

        older_layout = (
            "page   num  type   width height color comp bpc  enc interp  object ID x-ppi y-ppi\n"
            "-----------------------------------------------------------------------------\n"
            "   1     0 image    1024  1024  rgb     3   8  jpeg   yes      123  0   117   118\n"
        )
        older = parse_pdfimages_output(older_layout)
        self.assertEqual((older[0].x_ppi, older[0].y_ppi), (117.0, 118.0))


class TestWeasyBookAndWebAssets(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        td = cls._tmp.name
        cls.spec = lulu_casewrap_spec(8.5, 8.5, 24)
        shared = SPREAD_CSS_BASE + """
        .demo-box { position: absolute; left: 1.2in; top: 1.2in; width: 4in; height: 2in; background: #2F5D8C; }
        .demo-box-r { position: absolute; left: 10.0in; top: 1.2in; width: 4in; height: 2in; background: #B85233; }
        """
        front = '<div class="single-canvas" style="background:#253352;"><div class="demo-box"></div></div>'
        p1 = '<div class="single-canvas" style="background:#FAF6EE;"><div class="demo-box"></div></div>'
        sp1 = '<div class="spread-canvas" style="background:#FAF6EE;"><div class="demo-box"></div><div class="demo-box-r"></div></div>'
        last = '<div class="single-canvas" style="background:#FAF6EE;"><div class="demo-box"></div></div>'
        back = '<div class="single-canvas" style="background:#253352;"><div class="demo-box"></div></div>'

        cls.reader_pdf = os.path.join(td, "reader.pdf")
        cls.lulu_pdf = os.path.join(td, "lulu.pdf")
        cls.cover_pdf = os.path.join(td, "cover.pdf")
        compile_pdf(
            build_reader_html(front, p1, [("sp1", sp1)], last, back, title="Demo Reader", shared_css=shared, spec=cls.spec),
            cls.reader_pdf,
        )
        compile_pdf(
            build_lulu_interior_html(p1, [("sp1", sp1)], last, title="Demo Lulu", shared_css=shared, spec=cls.spec, expected_pages=4),
            cls.lulu_pdf,
        )
        compile_pdf(
            build_casewrap_cover_html(back, front, title="Demo Cover", shared_css=shared, spec=cls.spec, background="#253352"),
            cls.cover_pdf,
        )
        cls.web_config = WebAssetConfig(
            reader_dpi=72, lulu_dpi=72, panoramic_width=640, single_spread_width=320, page_size=(320, 320)
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_interior_builder_rejects_wrong_page_count(self) -> None:
        with self.assertRaises(ValueError):
            build_lulu_interior_html("<p>a</p>", [], "<p>b</p>", title="t", shared_css="", spec=self.spec)

    def test_web_assets_replace_stale_files(self) -> None:
        web_out = os.path.join(self._tmp.name, "web_assets")
        os.makedirs(os.path.join(web_out, "spreads"), exist_ok=True)
        stale_path = os.path.join(web_out, "spreads", "s99.webp")
        with open(stale_path, "wb") as fh:
            fh.write(b"stale")

        web_res = build_book_web_assets(
            self.reader_pdf,
            self.lulu_pdf,
            web_out,
            expected_spreads=5,
            expected_interior=4,
            config=self.web_config,
        )
        self.assertEqual(web_res["spreads"], 5)
        self.assertEqual(web_res["pages"], 6)
        self.assertFalse(os.path.exists(stale_path))
        self.assertTrue(os.path.isfile(os.path.join(web_out, "pages", "p05.webp")))
        for folder in ("spreads", "thumbs", "pages"):
            self.assertEqual(stat.S_IMODE(os.stat(os.path.join(web_out, folder)).st_mode), 0o755, folder)

        with self.assertRaises(RuntimeError):
            build_book_web_assets(self.reader_pdf, self.lulu_pdf, web_out, expected_spreads=9, config=self.web_config)

    def test_interrupted_web_asset_build_leaves_no_stage_folders(self) -> None:
        web_out = os.path.join(self._tmp.name, "web_interrupted")
        with mock.patch("harness_press.web_assets._swap_dir_cleanly", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                build_book_web_assets(self.reader_pdf, self.lulu_pdf, web_out, config=self.web_config)
        self.assertEqual([name for name in os.listdir(web_out) if name.startswith(".stage_")], [])

    def test_og_card_dimensions(self) -> None:
        og_path = os.path.join(self._tmp.name, "og.jpg")
        build_og_card(
            Image.new("RGB", (400, 400), (45, 70, 110)),
            og_path,
            gradient_top=(28, 41, 68),
            gradient_bottom=(46, 64, 98),
            text_items=[],
            glows=[OgGlow((740, 60, 1180, 500), (242, 193, 78, 26))],
            rule=OgRule((72, 282), (164, 282), (242, 193, 78), width=3),
        )
        with Image.open(og_path) as og_im:
            self.assertEqual(og_im.size, (1200, 630))


class TestRuntime(unittest.TestCase):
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

        text = (MODULE_ROOT / "SKILL.md").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\n"))
        fm = text.split("---\n", 2)[1]
        self.assertEqual([line.split(":", 1)[0] for line in fm.strip().splitlines()], ["name", "description"])
        desc = fm.split("description:", 1)[1].strip().strip('"').strip("'")
        self.assertLessEqual(len(desc), 310)

    def test_builders_import_without_pdfplumber(self) -> None:
        proc = subprocess.run(
            [
                PRESS_PYTHON_BIN,
                "-c",
                "import sys; sys.modules['pdfplumber'] = None\n"
                "import harness_press\n"
                "print(harness_press.build_reader_html.__name__)",
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "build_reader_html")

    def test_missing_module_is_one_line_naming_module_and_interpreter(self) -> None:
        interpreter = subprocess.run(
            [PRESS_PYTHON_BIN, "-c", "import sys; print(sys.executable)"], capture_output=True, text=True, check=True
        ).stdout.strip()
        cases = {
            "pdfplumber": "import sys; sys.modules['pdfplumber'] = None\n"
            "import harness_press\n"
            f"harness_press.preflight_pdf({str(MODULE_ROOT / 'SKILL.md')!r})",
            "PIL": "import sys; sys.modules['PIL'] = None\nimport harness_press",
            "weasyprint": "import sys; sys.modules['weasyprint'] = None\n"
            "import harness_press\n"
            "harness_press.compile_pdf('<p>x</p>', '/dev/null')",
        }
        for module, code in cases.items():
            proc = subprocess.run([PRESS_PYTHON_BIN, "-c", code], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 1, module)
            self.assertEqual(len(proc.stderr.strip().splitlines()), 1, proc.stderr)
            self.assertIn(repr(module), proc.stderr)
            self.assertIn(interpreter, proc.stderr)


if __name__ == "__main__":
    unittest.main()
