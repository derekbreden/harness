"""Canonical Lulu Press book specifications, bleed, spine, and cover wrap geometry."""

from __future__ import annotations

from dataclasses import asdict, dataclass

# Lulu's published hardcover casewrap spine table as (last page count of the row, spine_in);
# it covers 24-800 pages.
_CASEWRAP_SPINE_TABLE: tuple[tuple[int, float], ...] = (
    (84, 0.25),
    (140, 0.50),
    (168, 0.625),
    (194, 0.6875),
    (222, 0.75),
    (250, 0.8125),
    (278, 0.875),
    (306, 0.9375),
    (334, 1.00),
    (360, 1.0625),
    (388, 1.125),
    (416, 1.1875),
    (444, 1.25),
    (472, 1.3125),
    (500, 1.375),
    (528, 1.4375),
    (556, 1.50),
    (582, 1.5625),
    (610, 1.625),
    (638, 1.6875),
    (666, 1.75),
    (694, 1.8125),
    (722, 1.875),
    (750, 1.9375),
    (778, 2.00),
    (800, 2.0625),
)

# Pages per inch Lulu publishes for perfect-bound spines: 444 for its 60# uncoated and 80# coated
# book papers, 460 for the paper used in magazines and comic books.
PERFECT_BOUND_STOCK_PPI: dict[str, float] = {
    "60#": 444.0,
    "60#-uncoated": 444.0,
    "60#-cream": 444.0,
    "80#": 444.0,
    "80#-coated": 444.0,
    "magazine": 460.0,
}


@dataclass(frozen=True)
class BookSpec:
    """Print geometry for a Lulu Press interior, reader spread, and full-wrap cover."""

    name: str
    binding: str  # "casewrap" or "perfect-bound"
    trim_w_in: float
    trim_h_in: float
    pages: int
    stock: str
    bleed_in: float
    spine_w_in: float
    interior_w_in: float
    interior_h_in: float
    spread_w_in: float
    spread_h_in: float
    cover_w_in: float
    cover_h_in: float
    cover_wrap_in: float
    cover_panel_x_back_in: float
    cover_panel_x_front_in: float
    cover_panel_y_in: float
    safe_outer_in: float = 0.50
    safe_gutter_in: float = 0.50

    @property
    def spread_count(self) -> int:
        """Number of interior facing spreads (excluding p.1 recto and final verso)."""
        return max(0, (self.pages - 2) // 2)

    @property
    def reader_pages(self) -> int:
        """Total pages in a screen Reader Spreads PDF (cover, p1, spreads, last, back)."""
        return 4 + self.spread_count

    @property
    def spine_x_in(self) -> float:
        """Center spine fold X coordinate inside the canonical full-bleed spread."""
        return self.trim_w_in + self.bleed_in

    def to_dict(self) -> dict[str, object]:
        data = asdict(self)
        data["spread_count"] = self.spread_count
        data["reader_pages"] = self.reader_pages
        data["spine_x_in"] = self.spine_x_in
        return data


def _casewrap_spine_in(pages: int) -> float:
    if pages < 24:
        raise ValueError(f"Lulu casewrap requires at least 24 pages, got {pages}")
    for max_pages, spine in _CASEWRAP_SPINE_TABLE:
        if pages <= max_pages:
            return spine
    raise ValueError(f"Lulu's casewrap spine table ends at 800 pages, got {pages}")


def lulu_casewrap_spec(
    trim_w: float,
    trim_h: float,
    pages: int,
    *,
    stock: str = "80#",
    bleed_in: float = 0.125,
    name: str | None = None,
) -> BookSpec:
    """Compute Lulu Press Hardcover Casewrap dimensions for trim size and page count."""
    if trim_w <= 0 or trim_h <= 0:
        raise ValueError("Trim dimensions must be positive")
    if pages % 2 != 0:
        raise ValueError(f"Interior page count must be even, got {pages}")

    spine_w = _casewrap_spine_in(pages)
    interior_w = trim_w + 2.0 * bleed_in
    interior_h = trim_h + 2.0 * bleed_in
    spread_w = 2.0 * trim_w + 2.0 * bleed_in
    spread_h = interior_h

    # Casewrap adds 0.125" board overhang + 0.625" turn-in (0.75" wrap beyond trim,
    # i.e. 0.625" beyond the 0.125"-bled panel on left/right and 0.75" top/bottom).
    cover_wrap = 0.75
    panel_x_back = 0.625
    panel_x_front = panel_x_back + interior_w + spine_w
    panel_y = 0.75
    cover_w = 2.0 * trim_w + spine_w + 1.75
    cover_h = trim_h + 1.75

    spec_name = name or f"lulu-{trim_w:g}x{trim_h:g}-cw-{pages}"
    return BookSpec(
        name=spec_name,
        binding="casewrap",
        trim_w_in=trim_w,
        trim_h_in=trim_h,
        pages=pages,
        stock=stock,
        bleed_in=bleed_in,
        spine_w_in=spine_w,
        interior_w_in=interior_w,
        interior_h_in=interior_h,
        spread_w_in=spread_w,
        spread_h_in=spread_h,
        cover_w_in=cover_w,
        cover_h_in=cover_h,
        cover_wrap_in=cover_wrap,
        cover_panel_x_back_in=panel_x_back,
        cover_panel_x_front_in=panel_x_front,
        cover_panel_y_in=panel_y,
    )


def lulu_perfect_bound_spec(
    trim_w: float,
    trim_h: float,
    pages: int,
    *,
    stock: str = "80#",
    bleed_in: float = 0.125,
    ppi: float | None = None,
    name: str | None = None,
) -> BookSpec:
    """Compute Lulu Press Paperback Perfect Bound dimensions using (pages / ppi) + 0.06."""
    if trim_w <= 0 or trim_h <= 0:
        raise ValueError("Trim dimensions must be positive")
    if pages < 32 or pages % 2 != 0:
        raise ValueError(f"Lulu perfect-bound requires an even page count >= 32, got {pages}")

    if ppi is None:
        key = stock.strip().lower()
        if key not in PERFECT_BOUND_STOCK_PPI:
            raise ValueError(
                f"no published Lulu pages-per-inch figure for stock {stock!r}; "
                f"known stocks: {', '.join(sorted(PERFECT_BOUND_STOCK_PPI))} (or pass ppi=)"
            )
        ppi = PERFECT_BOUND_STOCK_PPI[key]

    spine_w = (pages / ppi) + 0.06
    interior_w = trim_w + 2.0 * bleed_in
    interior_h = trim_h + 2.0 * bleed_in
    spread_w = 2.0 * trim_w + 2.0 * bleed_in
    spread_h = interior_h
    cover_w = 2.0 * trim_w + spine_w + 2.0 * bleed_in
    cover_h = trim_h + 2.0 * bleed_in

    spec_name = name or f"lulu-{trim_w:g}x{trim_h:g}-pb-{pages}"
    return BookSpec(
        name=spec_name,
        binding="perfect-bound",
        trim_w_in=trim_w,
        trim_h_in=trim_h,
        pages=pages,
        stock=stock,
        bleed_in=bleed_in,
        spine_w_in=spine_w,
        interior_w_in=interior_w,
        interior_h_in=interior_h,
        spread_w_in=spread_w,
        spread_h_in=spread_h,
        cover_w_in=cover_w,
        cover_h_in=cover_h,
        cover_wrap_in=bleed_in,
        cover_panel_x_back_in=0.0,
        cover_panel_x_front_in=bleed_in + trim_w + spine_w,
        cover_panel_y_in=0.0,
    )


LULU_85X85_CW_32 = lulu_casewrap_spec(8.5, 8.5, 32, name="lulu-8.5x8.5-cw-32")
LULU_85X85_CW_40 = lulu_casewrap_spec(8.5, 8.5, 40, name="lulu-8.5x8.5-cw-40")
LULU_85X85_CW_30 = lulu_casewrap_spec(8.5, 8.5, 30, name="lulu-8.5x8.5-cw-30")
LULU_9X7_PB_32 = lulu_perfect_bound_spec(9.0, 7.0, 32, stock="80#", name="lulu-9x7-pb-32")

SPECS: dict[str, BookSpec] = {
    spec.name: spec
    for spec in (
        LULU_85X85_CW_32,
        LULU_85X85_CW_40,
        LULU_85X85_CW_30,
        LULU_9X7_PB_32,
    )
}


def get_spec(name: str) -> BookSpec:
    """Look up a registered Lulu spec by canonical name."""
    if name not in SPECS:
        raise KeyError(f"Unknown spec {name!r}; available: {', '.join(sorted(SPECS))}")
    return SPECS[name]


def list_specs() -> list[BookSpec]:
    """Return all registered canonical Lulu book specs."""
    return list(SPECS.values())
