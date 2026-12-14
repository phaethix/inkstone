"""core.comic.layout — page composition and lettering (caption / dialogue / sfx).

``LayoutEngine`` arranges generated panel images into comic pages (grid packing
with pagination past four panels per page) and, for the webtoon mode, stacks
them into a single vertical strip. Reader-visible text is drawn as:
caption (top narration bar), dialogue (rounded speech bubble), and sfx
(outlined onomatopoeia).

Pure PIL — no network, no external services.
"""

from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from core.comic.fonts import DEFAULT_CJK_FONT_SIZE, resolve_font, text_requires_cjk
from core.config import DEFAULT_PANELS_PER_PAGE, DEFAULT_WEBTOON_MAX_PIXELS, webtoon_max_pixels

# Re-export for callers/tests that historically imported from this module.
# Override with INKSTONE_WEBTOON_MAX_PIXELS; set it to 0 to disable the guard.
__all__ = ["DEFAULT_WEBTOON_MAX_PIXELS", "LayoutEngine", "PanelImage"]

# Smallest CJK size a caption bar will step down to. Below this the bar clips.
_MIN_CAPTION_SIZE = 9

# Inner padding of a dialogue bubble, shared with the box-fitting code in
# page_lettering so measuring and drawing wrap at exactly the same width.
BUBBLE_PAD = 10
# Soft warm paper tone: light enough for black ink, but not the glaring pure
# white of a UI sticker against cel-shaded art.
_BUBBLE_FILL = (250, 247, 240)
_BUBBLE_OUTLINE = (70, 62, 54)


def _webtoon_max_pixels() -> int:
    return webtoon_max_pixels()


@dataclass
class PanelImage:
    """One panel to place on a page."""

    image: Image.Image
    dialogue: str | None = None
    caption: str | None = None
    sfx: str | None = None
    caption_anchor: tuple[float, float] | None = None

    @property
    def art(self) -> Image.Image:
        """The panel's art with generated white bars cropped, cached once.

        Row sizing and placement must both see the same trimmed image: sizing
        the row by the raw ratio while placing the trimmed art letterboxes the
        cell with residual bands (the 3.4% white on page_c0001_p0000).
        """
        if getattr(self, "_art_cache", None) is None:
            self._art_cache = _trim_generated_border(self.image)
        return self._art_cache


def _line_height(font) -> int:
    """Line height for bubble text, robust across bitmap and truetype fonts."""
    getmetrics = getattr(font, "getmetrics", None)
    if getmetrics is not None:
        try:
            ascent, descent = getmetrics()
            if ascent + descent > 0:
                return int((ascent + descent) * 1.15)
        except Exception:  # noqa: BLE001 — fall through to width heuristic
            pass
    try:
        return int(font.getlength("Ag") * 1.2) or 12
    except Exception:  # noqa: BLE001
        return 12


# Cap on how much of one edge may be cropped. The real bars measured up to
# 9% of a side (76 of 832 rows); deliberate white vignettes are protected by
# the 100%-pure-white-run test itself, since a fade's boundary rows are
# never fully white across the whole edge.
_MAX_TRIM_RATIO = 0.15


def _trim_generated_border(image: Image.Image) -> Image.Image:
    """Crop white bars the image model drew on a panel's edges.

    The full-bleed style line suppresses most frames, but some panels still
    come back with white edges (c0000-p0000-g0000/g0002 framed on all four
    sides; c0001-p0000-g0003 with 76 white rows on top and 25 at the bottom
    but clean left/right). Requiring an all-edges frame skipped the second
    shape entirely and shipped the bars inside the cell as white bands, so
    each edge is now measured and cropped independently. A per-edge cap
    (``_MAX_TRIM_RATIO`` of that side) keeps deliberate white vignettes —
    sky glare, fog fades — alive: those fade to near-white gradually, so
    only a fully-white run of edge rows/columns is treated as a bar.
    """
    rgb = image.convert("RGB")
    width, height = rgb.size

    def _white(col: tuple[int, int, int]) -> bool:
        return col[0] > 238 and col[1] > 238 and col[2] > 238

    def _row_white(y: int) -> bool:
        return all(_white(rgb.getpixel((x, y))) for x in range(0, width, 4))

    def _col_white(x: int) -> bool:
        return all(_white(rgb.getpixel((x, y))) for y in range(0, height, 4))

    top_limit = max(2, int(height * _MAX_TRIM_RATIO))
    bottom_limit = max(2, int(height * _MAX_TRIM_RATIO))
    left_limit = max(2, int(width * _MAX_TRIM_RATIO))
    right_limit = max(2, int(width * _MAX_TRIM_RATIO))
    top = 0
    while top < top_limit and _row_white(top):
        top += 1
    bottom = height
    while bottom > max(top + 1, height - bottom_limit) and _row_white(bottom - 1):
        bottom -= 1
    left = 0
    while left < left_limit and _col_white(left):
        left += 1
    right = width
    while right > max(left + 1, width - right_limit) and _col_white(right - 1):
        right -= 1
    if top == 0 and bottom == height and left == 0 and right == width:
        return image
    if (bottom - top) < 16 or (right - left) < 16:
        return image
    return rgb.crop((left, top, right, bottom))
    return rgb.crop((left, top, right, bottom))


def _slice_offsets(start: int, rows: list[list[PanelImage]]) -> list[tuple[int, int]]:
    """(slice_start, slice_len) pairs for each row beginning at ``start``."""
    offsets: list[tuple[int, int]] = []
    pos = start
    for row in rows:
        offsets.append((pos, len(row)))
        pos += len(row)
    return offsets


class LayoutEngine:
    """Compose panel images into pages or a vertical webtoon strip."""

    def __init__(
        self,
        page_width: int = 1400,
        cell_height: int = 1000,
        bg=(255, 255, 255),
        font_path: str | None = None,
    ):
        self.page_width = page_width
        self.cell_height = cell_height
        self.bg = bg
        # Optional CJK font override for lettering; falls back to
        # INKSTONE_FONT_PATH then platform-known CJK fonts when None.
        self.font_path = font_path

    def compose(
        self, panels: list[PanelImage], output_dir, *, layout_mode: str = "page"
    ) -> list[str]:
        """Render ``panels`` to disk and return the written file paths.

        Args:
            panels: panels in reading order.
            output_dir: directory for the produced images.
            layout_mode: ``"page"`` for grid pages (``page_01.png`` ...) or
                ``"webtoon"`` for a single vertical ``webtoon.png``.
        """
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        if layout_mode == "webtoon":
            return self._compose_webtoon(panels, output_dir)
        return self._compose_pages(panels, output_dir)

    def compose_single_page(self, panels: list[PanelImage]) -> Image.Image:
        """Render exactly these panels onto one page canvas without paginating."""
        return self._render_page(panels)

    # ------------------------------------------------------------------ #
    # Page mode
    # ------------------------------------------------------------------ #
    def _compose_pages(self, panels: list[PanelImage], output_dir: Path) -> list[str]:
        pages = self._paginate(panels, per_page=DEFAULT_PANELS_PER_PAGE)
        paths: list[str] = []
        for i, page_panels in enumerate(pages, start=1):
            canvas = self._render_page(page_panels)
            path = output_dir / f"page_{i:02d}.png"
            canvas.save(path)
            paths.append(str(path))
        return paths

    @staticmethod
    def _paginate(
        panels: list[PanelImage], per_page: int = DEFAULT_PANELS_PER_PAGE
    ) -> list[list[PanelImage]]:
        if not panels:
            return []
        return [panels[i : i + per_page] for i in range(0, len(panels), per_page)]

    @staticmethod
    def _cols_for(n: int) -> int:
        return {1: 1, 2: 2, 3: 3, 4: 2}.get(n, 2)

    def _lettering_reserve(self, panel: PanelImage, cell_w: int) -> int:
        """Extra vertical space needed inside a cell for caption/dialogue/sfx."""
        reserve = 0
        text_w = int(cell_w * 0.8)
        if panel.caption:
            reserve += self._bubble_height(panel.caption, text_w) + 24
        if panel.dialogue:
            reserve += self._bubble_height(panel.dialogue, text_w) + 40
        if panel.sfx:
            reserve += self._bubble_height(panel.sfx, int(cell_w * 0.45)) + 16
        return reserve

    def _row_height(self, row_panels: list[PanelImage], cell_w: int) -> int:
        """Height a row actually needs: the tallest contained panel. A fixed
        cell height letterboxes square art into tall cells — 1024x1024 panels
        in a 3-up row left the page over half blank.

        Lettering (caption/dialogue/sfx) is *overlaid* on the art by
        ``_place_panel``, so it adds no height: a reserve here inflated rows
        with a talkative panel and left white bands under its silent
        neighbors (page_c0001_p0000 row 2).
        """
        fitted = 0
        for panel in row_panels:
            img = panel.image
            fitted = max(fitted, int(cell_w * img.height / img.width) if img.width else 0)
        return max(fitted, 1)

    def _row_layout(self, row_panels: list[PanelImage], page_width: int) -> tuple[list[int], int]:
        """Column widths and row height for one row of mixed-aspect panels.

        A fixed grid (``page_width // cols``) plus ``ImageOps.contain``
        letterboxes any panel whose aspect differs from its tallest row-mate:
        page_c0000_p0000 row 0 packed a 1536x1024 wide panel next to an
        832x1248 tall one into two 700-wide cells, leaving 291px of pure
        white above and below the wide art — the blank rectangles in the
        user's comic.pdf screenshots. shape_hint-driven panel sizes made
        the ratios even more mixed (1.5 / 0.67 / 1.0), amplifying the gaps.

        Sizing each column in proportion to its panel's own aspect ratio
        gives every panel in the row the same height:
            width_i = page_width * ratio_i / sum(ratio)
            height  = width_i / ratio_i = page_width / sum(ratio)
        contain then fills each cell exactly, with no cropping, squashing,
        or white bands. Equal ratios keep the old even split.
        """
        ratios = []
        for panel in row_panels:
            img = panel.art
            ratios.append(max(img.width / img.height, 0.05) if img.height else 1.0)
        total = sum(ratios)
        widths = [int(page_width * r / total) for r in ratios]
        # Integer rounding can leave a few pixels stranded; give them to the
        # last column so the row still tiles the full page width exactly.
        widths[-1] += page_width - sum(widths)
        row_height = max(1, int(page_width / total))
        return widths, row_height

    def _render_page(self, page_panels: list[PanelImage]) -> Image.Image:
        if not page_panels:
            return Image.new("RGB", (self.page_width, self.cell_height), self.bg)
        # Pack panels into as many rows as the target page shape needs. One
        # full-width row per page produced 1400x381 strips (3.67:1) that no
        # reader displays well; rows break once the page would grow wider
        # than the ~2:3 portrait manga page shape.
        row_groups = self._rows_for_page(page_panels)
        y = 0
        row_layouts: list[tuple[int, list[int], int]] = []
        for in_row in row_groups:
            widths, height = self._row_layout(in_row, self.page_width)
            row_layouts.append((y, widths, height))
            y += height
        canvas = Image.new("RGB", (self.page_width, y), self.bg)
        idx = 0
        for r, in_row in enumerate(row_groups):
            row_y, widths, row_h = row_layouts[r]
            for c in range(len(in_row)):
                panel = page_panels[idx]
                x0 = sum(widths[:c])
                x1 = x0 + widths[c]
                box = (x0, row_y, x1, row_y + row_h)
                self._place_panel(canvas, panel, box)
                idx += 1
        return canvas

    # Target page aspect (width / height) the packing aims for. Manga pages
    # are ~0.68 (2:3); a single row of equal 3:2 panels lands at 0.74.
    _TARGET_PAGE_ASPECT = 0.72
    # Per-row penalty in the split search. Keeps pages from shattering into
    # one-panel rows: an extra row only pays off when it moves the page
    # aspect meaningfully closer to the target.
    _ROW_PENALTY = 0.06

    def _rows_for_page(self, page_panels: list[PanelImage]) -> list[list[PanelImage]]:
        """Split panels into consecutive rows shaped like a manga page.

        Dynamic search over consecutive splits (panels keep reading order;
        n is at most a page budget, so 2^(n-1) candidates stay tiny). Cost is
        the page's distance from the target aspect plus a small per-row
        penalty, so a 3-wide-panel page becomes two rows (ratio ~1.0) instead
        of one 3.67:1 strip or three shattered single-panel rows.
        """
        n = len(page_panels)
        if n == 0:
            return []
        # Row heights for every consecutive slice, computed once.
        slice_height = {}
        for i in range(n):
            for j in range(i + 1, n + 1):
                _, height = self._row_layout(page_panels[i:j], self.page_width)
                slice_height[(i, j)] = height
        # best[i] = (cost, rows) for panels[i:].
        best: dict[int, tuple[float, list[list[PanelImage]]]] = {n: (0.0, [])}
        for i in range(n - 1, -1, -1):
            for j in range(i + 1, n + 1):
                if j not in best:
                    continue
                cost_rows, rows = best[j]
                height = slice_height[(i, j)]
                # Ratio of the full page if these rows stacked below ours.
                total_h = height + sum(
                    slice_height[(k, k + offset_len)] for k, offset_len in _slice_offsets(j, rows)
                )
                ratio = self.page_width / max(1, total_h)
                cost = abs(ratio - self._TARGET_PAGE_ASPECT) + self._ROW_PENALTY * len(rows)
                cost += cost_rows
                if i not in best or cost < best[i][0]:
                    best[i] = (cost, [page_panels[i:j]] + rows)
        return best[0][1]

    def _place_panel(
        self, canvas: Image.Image, panel: PanelImage, box: tuple[int, int, int, int]
    ) -> None:
        x0, y0, x1, y1 = box
        cw, ch = x1 - x0, y1 - y0
        # Contain (letterbox) — never stretch into the cell aspect. The art
        # already has generated white bars cropped (cached on PanelImage.art,
        # the same copy row sizing used, so cells fill without residual bands).
        fitted = ImageOps.contain(panel.art, (cw, ch))
        px = x0 + (cw - fitted.width) // 2
        py = y0 + (ch - fitted.height) // 2
        canvas.paste(fitted, (px, py))
        draw = ImageDraw.Draw(canvas)
        sfx_top = y0 + 12
        if panel.caption:
            # Caption bars follow their text, like dialogue bubbles, instead of
            # always spanning 90% of the panel.
            inset = round(min(fitted.width, fitted.height) * 0.06)
            bw, bh = self._fit_dialogue_box(
                panel.caption,
                max(1, fitted.width - 2 * inset),
                max(1, fitted.height - 2 * inset),
            )
            bx = px + (fitted.width - bw) // 2
            by = py + inset
            if panel.caption_anchor is not None:
                center_x, center_y = panel.caption_anchor
                bx = round(center_x * canvas.width - bw / 2)
                by = round(center_y * canvas.height - bh / 2)
                bx = min(max(bx, px + inset), px + fitted.width - inset - bw)
                by = min(max(by, py + inset), py + fitted.height - inset - bh)
            self._draw_caption(draw, (bx, by, bw, bh), panel.caption)
            sfx_top = by + bh + 8
        if panel.dialogue:
            # The bubble width follows the text, not 80% of the cell: a short
            # line must not leave a near-full-width empty bar across the art.
            bw, bh = self._fit_dialogue_box(
                panel.dialogue,
                max(24, cw - 16),
                max(24, ch - 16),
            )
            bx = x0 + (cw - bw) // 2
            by = y1 - bh - 12
            bx = min(max(bx, x0 + 4), max(x0 + 4, x1 - 4 - bw))
            by = min(max(by, y0 + 4), max(y0 + 4, y1 - 4 - bh))
            self._draw_bubble(draw, (bx, by, bw, bh), panel.dialogue)
        if panel.sfx:
            bw = int(cw * 0.45)
            bh = self._bubble_height(panel.sfx, bw)
            bx = x1 - bw - 12
            self._draw_sfx(draw, (bx, sfx_top, bw, bh), panel.sfx)

    # ------------------------------------------------------------------ #
    # Webtoon mode
    # ------------------------------------------------------------------ #
    def _panel_strip_height(self, panel: PanelImage, width: int) -> int:
        img_w, img_h = panel.image.size
        h = int(width * img_h / img_w) if img_w else width
        if panel.caption:
            h += self._bubble_height(panel.caption, int(width * 0.9)) + 24
        if panel.dialogue:
            h += self._bubble_height(panel.dialogue, int(width * 0.8)) + 40
        if panel.sfx:
            h += self._bubble_height(panel.sfx, int(width * 0.45)) + 16
        return h

    def _compose_webtoon(self, panels: list[PanelImage], output_dir: Path) -> list[str]:
        if not panels:
            return []
        width = self.page_width
        limit = _webtoon_max_pixels()
        total_h = sum(self._panel_strip_height(panel, width) for panel in panels)
        if limit and width * total_h > limit:
            raise ValueError(
                f"webtoon canvas would be {width}x{total_h}px "
                f"({width * total_h / 1e6:.0f}MP, over the {limit / 1e6:.0f}MP limit); "
                "re-run with --format page, or raise INKSTONE_WEBTOON_MAX_PIXELS "
                "(0 disables the guard)"
            )
        scaled: list[Image.Image] = []
        for panel in panels:
            img = panel.image.convert("RGB")
            h = int(width * img.height / img.width) if img.width else width
            scaled_panel = img.resize((width, h))
            extra_top = 0
            extra_bot = 0
            if panel.caption:
                extra_top += self._bubble_height(panel.caption, int(width * 0.9)) + 24
            if panel.dialogue:
                extra_bot += self._bubble_height(panel.dialogue, int(width * 0.8)) + 40
            if panel.sfx:
                extra_bot += self._bubble_height(panel.sfx, int(width * 0.45)) + 16
            if extra_top or extra_bot:
                framed = Image.new("RGB", (width, h + extra_top + extra_bot), self.bg)
                framed.paste(scaled_panel, (0, extra_top))
                draw = ImageDraw.Draw(framed)
                y = 12
                if panel.caption:
                    bw = int(width * 0.9)
                    bh = self._bubble_height(panel.caption, bw)
                    self._draw_caption(draw, ((width - bw) // 2, y, bw, bh), panel.caption)
                    y += bh + 12
                y_bot = extra_top + h + 12
                if panel.sfx:
                    bw = int(width * 0.45)
                    bh = self._bubble_height(panel.sfx, bw)
                    self._draw_sfx(draw, (width - bw - 12, y_bot, bw, bh), panel.sfx)
                    y_bot += bh + 8
                if panel.dialogue:
                    bw = int(width * 0.8)
                    bh = self._bubble_height(panel.dialogue, bw)
                    self._draw_bubble(draw, ((width - bw) // 2, y_bot, bw, bh), panel.dialogue)
                scaled_panel = framed
            scaled.append(scaled_panel)
        canvas = Image.new("RGB", (width, total_h), self.bg)
        y = 0
        for s in scaled:
            canvas.paste(s, (0, y))
            y += s.height
        path = output_dir / "webtoon.png"
        canvas.save(path)
        return [str(path)]

    # ------------------------------------------------------------------ #
    # Lettering drawers
    # ------------------------------------------------------------------ #
    def _bubble_height(self, text: str, width: int) -> int:
        font, _source = resolve_font(text, font_path=self.font_path)
        lines = self._wrap_text(text, font, width - 20)
        return max(50, len(lines) * _line_height(font) + 20)

    def _fit_dialogue_box(self, text: str, max_width: int, max_height: int) -> tuple[int, int]:
        """Shrink a dialogue bubble to the text, with the same pad as drawing."""
        font, _source = resolve_font(text, font_path=self.font_path)
        inner = max(8, max_width - 2 * BUBBLE_PAD)
        lines = self._wrap_text(text, font, inner)
        longest = max((font.getlength(line) for line in lines), default=0.0)
        width = min(max_width, max(24, int(longest) + 2 * BUBBLE_PAD))
        height = min(max_height, self._bubble_height(text, width))
        return width, height

    def _draw_bubble(
        self,
        draw: ImageDraw.ImageDraw,
        box: tuple[int, int, int, int],
        text: str,
        *,
        fill: tuple[int, int, int] | None = None,
        ink: str = "black",
    ) -> None:
        x, y, w, h = box
        pad = BUBBLE_PAD
        bubble_fill = fill if fill is not None else _BUBBLE_FILL
        # Pillow treats the right and bottom as inclusive, so the outline
        # ends on the last pixel inside the box.
        draw.rounded_rectangle(
            [x, y, x + w - 1, y + h - 1],
            radius=12,
            fill=bubble_fill,
            outline=_BUBBLE_OUTLINE,
            width=1,
        )
        max_w = w - 2 * pad
        font, lines = self._fitted_caption(text, max(1, max_w), h)
        ty = y + pad
        line_h = _line_height(font)
        limit = y + h - pad
        for line in lines:
            if ty + line_h > limit:
                break
            if max_w < 1 or font.getlength(line) > max_w:
                continue
            draw.text((x + pad, ty), line, fill=ink, font=font)
            ty += line_h

    def _caption_block_height(self, font: ImageFont.ImageFont, lines: list[str]) -> int:
        return len(lines) * _line_height(font) + 20

    def _fitted_caption(
        self, text: str, max_width: int, max_height: int
    ) -> tuple[ImageFont.ImageFont, list[str]]:
        """Lines that stay inside a caption bar.

        A bar already tall enough and wide enough keeps the resolved size. A CJK
        caption that wraps past the bar, or a line wider than the bar, steps the
        font down. A bitmap font cannot change size.
        """
        font, source = resolve_font(text, font_path=self.font_path)
        lines = self._wrap_text(text, font, max_width)
        if source in {"default", "default-no-cjk"}:
            return font, lines
        size = DEFAULT_CJK_FONT_SIZE
        too_wide = any(font.getlength(line) > max_width for line in lines)
        while size > _MIN_CAPTION_SIZE and (
            self._caption_block_height(font, lines) > max_height or too_wide
        ):
            size -= 1
            font, _source = resolve_font(text, size=size, font_path=self.font_path)
            lines = self._wrap_text(text, font, max_width)
            too_wide = any(font.getlength(line) > max_width for line in lines)
        return font, lines

    def _draw_caption(
        self,
        draw: ImageDraw.ImageDraw,
        box: tuple[int, int, int, int],
        text: str,
        *,
        fill: tuple[int, int, int] | None = None,
        ink: str = "black",
    ) -> None:
        """Soft narration bar (not a speech bubble, not a hard white sticker)."""
        x, y, w, h = box
        pad = 10
        bubble_fill = fill if fill is not None else _BUBBLE_FILL
        draw.rounded_rectangle(
            [x, y, x + w - 1, y + h - 1],
            radius=8,
            fill=bubble_fill,
            outline=_BUBBLE_OUTLINE,
            width=1,
        )
        max_w = w - 2 * pad
        font, lines = self._fitted_caption(text, max(1, max_w), h)
        ty = y + pad
        line_h = _line_height(font)
        limit = y + h - pad
        for line in lines:
            if ty + line_h > limit:
                break
            if max_w < 1 or font.getlength(line) > max_w:
                continue
            draw.text((x + pad, ty), line, fill=ink, font=font)
            ty += line_h

    def _draw_sfx(
        self, draw: ImageDraw.ImageDraw, box: tuple[int, int, int, int], text: str
    ) -> None:
        """Outlined onomatopoeia — no bubble chrome."""
        x, y, w, h = box
        # Stroke is ±2 and the glyph antialias is about one more pixel.
        inset = 4
        max_w = w - 2 * inset
        if max_w < 1:
            return
        font, lines = self._fitted_caption(text, max_w, h)
        line_h = _line_height(font)
        tx = x + inset
        ty = y + inset
        limit = y + h - inset
        for line in lines:
            if ty + line_h > limit:
                break
            if font.getlength(line) > max_w:
                continue
            # Stroke then fill for a crude comic SFX look.
            for dx, dy in ((-2, 0), (2, 0), (0, -2), (0, 2), (-1, -1), (1, 1)):
                draw.text((tx + dx, ty + dy), line, fill="white", font=font)
            draw.text((tx, ty), line, fill="black", font=font)
            ty += line_h

    @staticmethod
    def _wrap_text(text: str, font: ImageFont.ImageFont, max_width: int) -> list[str]:
        lines: list[str] = []
        for paragraph in text.split("\n"):
            if not paragraph:
                lines.append("")
                continue
            if text_requires_cjk(paragraph):
                has_word = any(ch not in " \n" and not text_requires_cjk(ch) for ch in paragraph)
                if has_word:
                    lines.extend(LayoutEngine._wrap_mixed(paragraph, font, max_width))
                else:
                    lines.extend(LayoutEngine._wrap_chars(paragraph, font, max_width))
            else:
                lines.extend(LayoutEngine._wrap_words(paragraph, font, max_width))
        return lines or [""]

    @staticmethod
    def _wrap_mixed(text: str, font: ImageFont.ImageFont, max_width: int) -> list[str]:
        """Char-wrap CJK and keep each Latin word on one line."""
        tokens: list[str] = []
        word = ""
        for char in text:
            if char == " ":
                if word:
                    tokens.append(word)
                    word = ""
                tokens.append(" ")
            elif text_requires_cjk(char):
                if word:
                    tokens.append(word)
                    word = ""
                tokens.append(char)
            else:
                word += char
        if word:
            tokens.append(word)

        lines: list[str] = []
        cur = ""
        pending_space = False
        for token in tokens:
            if token == " ":
                if cur and font.getlength(cur + " ") <= max_width:
                    cur += " "
                    pending_space = False
                else:
                    pending_space = True
                continue
            if font.getlength(cur + token) <= max_width:
                cur += token
                pending_space = False
                continue
            moved = LayoutEngine._hang_date_mark(cur, token, font, max_width)
            if moved is None:
                moved = LayoutEngine._hang_duration(cur, token, font, max_width)
            if moved is None:
                moved = LayoutEngine._hang_operator(cur, token, font, max_width)
            if moved is None:
                moved = LayoutEngine._rebreak_for_punctuation(cur, token, font, max_width)
            if moved is None:
                moved = LayoutEngine._hang_spaced_unit(
                    cur, token, font, max_width, want_space=pending_space
                )
            pending_space = False
            if moved is not None:
                head, cur = moved
                if head:
                    lines.append(head)
                continue
            if cur.strip():
                lines.append(cur.rstrip())
            if font.getlength(token) <= max_width:
                cur = token
            else:
                broken = LayoutEngine._wrap_clock(token, font, max_width)
                if broken is None:
                    broken = LayoutEngine._wrap_grouped_number(token, font, max_width)
                if broken is None:
                    broken = LayoutEngine._wrap_number_unit(token, font, max_width)
                if broken is None:
                    broken = LayoutEngine._wrap_date(token, font, max_width)
                if broken is None:
                    broken = LayoutEngine._wrap_numeric_expression(token, font, max_width)
                if broken is None:
                    broken = LayoutEngine._wrap_range(token, font, max_width)
                if broken is None:
                    broken = LayoutEngine._wrap_chars(token, font, max_width)
                lines.extend(broken[:-1])
                cur = broken[-1] if broken else ""
        if cur.strip():
            lines.append(cur.rstrip())
        return lines

    @staticmethod
    def _rebreak_for_punctuation(
        cur: str, token: str, font: ImageFont.ImageFont, max_width: int
    ) -> tuple[str, str] | None:
        """Keep a closing mark with the previous glyph, and an opening mark with the next."""
        no_start = (
            "，。！？、；：」』】）》〉〕］｝”’…—～·%％℃°‰′″℉Ωμ"
            "㎡㎏㎝㎜㎞¥$€£￥元块角分个只名位岁,.;:!?)]"
        )
        no_end = "「『【（《〈〔［｛“‘([{"
        body = cur.rstrip()
        if len(body) < 2 or not token:
            return None
        closing_run = all(char in no_start for char in token)
        opening_tail = len(token) == 1 and body[-1] in no_end
        if not closing_run and not opening_tail:
            return None
        head, tail = body[:-1], body[-1]
        # Pulling the last glyph must not leave an opening mark alone on the line above,
        # and must not split a Latin word to hang a mark. A digit may take the mark.
        if head and head[-1] in no_end:
            return None
        if closing_run and tail.isascii() and tail.isalpha():
            return None
        moved = tail + token
        if closing_run and cur.endswith(" "):
            spaced = tail + " " + token
            if font.getlength(spaced) <= max_width:
                moved = spaced
        if font.getlength(moved) > max_width:
            return None
        return head, moved

    @staticmethod
    def _hang_date_mark(
        cur: str, token: str, font: ImageFont.ImageFont, max_width: int
    ) -> tuple[str, str] | None:
        """Keep a date or time mark with the field it closes when that group fits."""
        bounds = {
            "年": (4, 4),
            "月": (1, 2),
            "日": (1, 2),
            "时": (1, 2),
            "点": (1, 2),
            "分": (1, 2),
            "秒": (1, 2),
            "号": (1, 2),
        }.get(token)
        if bounds is None:
            return None
        low, high = bounds
        body = cur.rstrip()
        if not body or not body[-1].isdigit():
            return None
        end = len(body)
        start = end
        while start > 0 and body[start - 1].isdigit():
            start -= 1
        if not low <= end - start <= high:
            return None
        if start > 0 and body[start - 1] in "-–/.:":
            return None
        hung = body[start:end] + token
        if font.getlength(hung) > max_width:
            return None
        return body[:start].rstrip(), hung

    @staticmethod
    def _hang_duration(
        cur: str, token: str, font: ImageFont.ImageFont, max_width: int
    ) -> tuple[str, str] | None:
        """Keep a two-character unit intact, and with the number when that fits."""
        stems = {
            "时": "小",
            "钟": "分秒",
            "斤": "公",
            "里": "公",
            "米": "厘毫千",
            "克": "千",
            "升": "毫公",
            "分": "公",
        }.get(token)
        if stems is None:
            return None
        body = cur.rstrip()
        if len(body) < 2 or body[-1] not in stems:
            return None
        end = len(body) - 1
        start = end
        while start > 0 and body[start - 1].isdigit():
            start -= 1
        if start > 1 and body[start - 1] == "." and body[start - 2].isdigit():
            start -= 1
            while start > 0 and body[start - 1].isdigit():
                start -= 1
        if start > 0 and body[start - 1] in ",，":
            start = end
        unit = body[end:] + token
        group = body[start:end] + unit
        if start < end and font.getlength(group) <= max_width:
            return body[:start].rstrip(), group
        if font.getlength(unit) <= max_width:
            return body[:end].rstrip(), unit
        return None

    @staticmethod
    def _hang_operator(
        cur: str, token: str, font: ImageFont.ImageFont, max_width: int
    ) -> tuple[str, str] | None:
        """Keep a fullwidth plus or minus with the operand before it."""
        if token not in "+＋−－":
            return None
        body = cur.rstrip()
        if not body or not body[-1].isdigit():
            return None
        end = len(body)
        start = end
        while start > 0 and body[start - 1].isdigit():
            start -= 1
        if start > 1 and body[start - 1] == "." and body[start - 2].isdigit():
            start -= 1
            while start > 0 and body[start - 1].isdigit():
                start -= 1
        if start > 0 and body[start - 1] in ",，":
            return None
        hung = body[start:end] + token
        if font.getlength(hung) > max_width:
            return None
        return body[:start].rstrip(), hung

    @staticmethod
    def _hang_spaced_unit(
        cur: str,
        token: str,
        font: ImageFont.ImageFont,
        max_width: int,
        *,
        want_space: bool = False,
    ) -> tuple[str, str] | None:
        """Keep a spaced letter unit with the previous number when that group fits."""
        body = cur.rstrip()
        if not body or not body[-1].isdigit() or not token.isascii() or not token.isalpha():
            return None
        gap = " " if cur.endswith(" ") or want_space else ""
        if len(body) >= 3 and body[-3] == ":" and body[-2].isdigit():
            field = body[-2:]
            hung = field + gap + token
            if font.getlength(hung) <= max_width:
                return body[: -len(field)].rstrip(), hung
            return None
        end = len(body)
        start = end
        while start > 0 and body[start - 1].isdigit():
            start -= 1
        if start > 1 and body[start - 1] == "." and body[start - 2].isdigit():
            start -= 1
            while start > 0 and body[start - 1].isdigit():
                start -= 1
        operand = body[start:end]
        fields = [operand]
        if "." not in operand and len(operand) > 1:
            fields.append(operand[-1])
        for field in fields:
            hung = field + gap + token
            if font.getlength(hung) <= max_width:
                return body[: -len(field)].rstrip(), hung
        return None

    @staticmethod
    def _wrap_clock(token: str, font: ImageFont.ImageFont, max_width: int) -> list[str] | None:
        """Keep each clock field intact, and hang its colon on the previous field."""
        start = 0
        while start < len(token) and token[start].isascii() and token[start].isalpha():
            start += 1
        end = len(token)
        while end > start and token[end - 1].isascii() and token[end - 1].isalpha():
            end -= 1
        prefix, body, suffix = token[:start], token[start:end], token[end:]
        if prefix or suffix:
            lines = LayoutEngine._wrap_clock(body, font, max_width)
            if lines is None:
                return None
            if prefix:
                if font.getlength(prefix + lines[0]) <= max_width:
                    lines[0] = prefix + lines[0]
                elif font.getlength(prefix) <= max_width:
                    lines.insert(0, prefix)
                else:
                    return None
            if suffix:
                if font.getlength(lines[-1] + suffix) <= max_width:
                    lines[-1] += suffix
                elif font.getlength(suffix) <= max_width:
                    lines.append(suffix)
                else:
                    return None
            return lines
        parts = token.split(":")
        if not 2 <= len(parts) <= 3:
            return None
        hour, *rest = parts
        if not hour.isdigit() or not 1 <= len(hour) <= 2:
            return None
        if any(len(part) != 2 or not part.isdigit() for part in rest):
            return None
        if len(rest) == 1:
            mark = f":{rest[0]}"
            for start in range(len(hour)):
                hung = hour[start:] + mark
                if font.getlength(hung) <= max_width:
                    head = hour[:start]
                    return [head, hung] if head else [hung]
            return None
        lines: list[str] = []
        cur = ""
        for field in (hour, *rest):
            while True:
                piece = field if not cur else f":{field}"
                if font.getlength(cur + piece) <= max_width:
                    cur += piece
                    break
                if ":" in cur:
                    head, tail = cur.rsplit(":", 1)
                    if (
                        tail
                        and font.getlength(head + ":") <= max_width
                        and font.getlength(tail) <= max_width
                    ):
                        lines.append(head + ":")
                        cur = tail
                        continue
                if (
                    cur
                    and font.getlength(cur + ":") <= max_width
                    and font.getlength(field) <= max_width
                ):
                    lines.append(cur + ":")
                    cur = field
                    break
                return None
        if cur:
            lines.append(cur)
        return lines

    @staticmethod
    def _wrap_grouped_number(
        token: str, font: ImageFont.ImageFont, max_width: int
    ) -> list[str] | None:
        """Keep each thousands group intact, and hang its comma on the previous digit."""
        unit = ""
        body = token
        split = len(token)
        while split > 0 and token[split - 1].isascii() and token[split - 1].isalpha():
            split -= 1
        if 0 < split < len(token):
            unit = token[split:]
            body = token[:split]
        fraction = ""
        if body.count(".") == 1:
            body, fraction = body.split(".", 1)
            if not fraction.isdigit():
                return None
        elif "." in body:
            return None
        parts = body.split(",")
        if len(parts) < 2 or not parts[0].isdigit() or not 1 <= len(parts[0]) <= 3:
            return None
        if any(len(part) != 3 or not part.isdigit() for part in parts[1:]):
            return None
        lines: list[str] = []
        cur = ""
        for part in parts:
            piece = part if not cur else f",{part}"
            if font.getlength(cur + piece) <= max_width:
                cur += piece
                continue
            if cur and font.getlength(cur + ",") <= max_width and font.getlength(part) <= max_width:
                lines.append(cur + ",")
                cur = part
                continue
            return None
        if fraction:
            attached = False
            while not attached:
                if font.getlength(cur + "." + fraction) <= max_width:
                    cur = cur + "." + fraction
                    attached = True
                    break
                if font.getlength(cur + ".") <= max_width and font.getlength(fraction) <= max_width:
                    lines.append(cur + ".")
                    cur = fraction
                    attached = True
                    break
                if "," not in cur:
                    break
                head, tail = cur.rsplit(",", 1)
                if (
                    not tail
                    or font.getlength(head + ",") > max_width
                    or font.getlength(tail) > max_width
                ):
                    break
                lines.append(head + ",")
                cur = tail
            if not attached:
                return None
        if unit:
            if font.getlength(cur + unit) <= max_width:
                cur += unit
            elif font.getlength(unit) <= max_width:
                if cur:
                    lines.append(cur)
                cur = unit
            else:
                return None
        if cur:
            lines.append(cur)
        return lines

    @staticmethod
    def _wrap_date(token: str, font: ImageFont.ImageFont, max_width: int) -> list[str] | None:
        """Keep a date's year, month, and day intact, and hang each separator."""
        if token.count("-") == 2 and "/" not in token:
            sep = "-"
        elif token.count("/") == 2 and "-" not in token:
            sep = "/"
        else:
            return None
        year, month, day = token.split(sep)
        if not (
            len(year) == 4
            and year.isdigit()
            and len(month) == 2
            and month.isdigit()
            and len(day) == 2
            and day.isdigit()
        ):
            return None
        lines: list[str] = []
        cur = ""
        for field in (year, month, day):
            while True:
                piece = field if not cur else sep + field
                if font.getlength(cur + piece) <= max_width:
                    cur += piece
                    break
                if sep in cur:
                    head, tail = cur.rsplit(sep, 1)
                    if (
                        tail
                        and font.getlength(head + sep) <= max_width
                        and font.getlength(tail) <= max_width
                    ):
                        lines.append(head + sep)
                        cur = tail
                        continue
                if (
                    cur
                    and font.getlength(cur + sep) <= max_width
                    and font.getlength(field) <= max_width
                ):
                    lines.append(cur + sep)
                    cur = field
                    break
                return None
        if cur:
            lines.append(cur)
        return lines

    @staticmethod
    def _wrap_numeric_expression(
        token: str, font: ImageFont.ImageFont, max_width: int
    ) -> list[str] | None:
        """Keep both operands intact, and keep a trailing unit on the second."""
        split = len(token)
        while split > 0 and token[split - 1].isascii() and token[split - 1].isalpha():
            split -= 1
        if split > 0 and token[split - 1] in "㎡㎏㎝㎜㎞℃°‰′″℉Ωμ％%":
            split -= 1
        unit = token[split:]
        body = token[:split]
        operators = [mark for mark in ("×", "x", "*", "/", "+", "＋", "−", "－") if mark in body]
        if len(operators) != 1 or body.count(operators[0]) != 1:
            return None
        operator = operators[0]
        left, right = body.split(operator, 1)

        def _operand(part: str) -> bool:
            if not part or part.count(".") > 1 or part.startswith(".") or part.endswith("."):
                return False
            return part.replace(".", "", 1).isdigit()

        if not _operand(left) or not _operand(right):
            return None
        right += unit
        if font.getlength(body + unit) <= max_width:
            return [body + unit]
        hung = left + operator
        if font.getlength(hung) <= max_width and font.getlength(right) <= max_width:
            return [hung, right]
        opened = operator + right
        if font.getlength(left) <= max_width and font.getlength(opened) <= max_width:
            return [left, opened]
        return None

    @staticmethod
    def _wrap_range(token: str, font: ImageFont.ImageFont, max_width: int) -> list[str] | None:
        """Keep both sides of a number range intact, and hang the dash on the first."""
        dashes = [mark for mark in ("-", "–") if mark in token]
        if len(dashes) != 1 or token.count(dashes[0]) != 1:
            return None
        dash = dashes[0]
        left, right = token.split(dash, 1)
        if not left.isdigit() or not right.isdigit():
            return None
        if font.getlength(token) <= max_width:
            return [token]
        hung = left + dash
        if font.getlength(hung) <= max_width and font.getlength(right) <= max_width:
            return [hung, right]
        opened = dash + right
        if font.getlength(left) <= max_width and font.getlength(opened) <= max_width:
            return [left, opened]
        return None

    @staticmethod
    def _wrap_number_unit(
        token: str, font: ImageFont.ImageFont, max_width: int
    ) -> list[str] | None:
        """Keep a letter unit with the last digit when that group fits the line."""
        split = 0
        seen_dot = False
        while split < len(token):
            char = token[split]
            if char.isdigit():
                split += 1
                continue
            if (
                char == "."
                and not seen_dot
                and split > 0
                and split + 1 < len(token)
                and token[split + 1].isdigit()
            ):
                seen_dot = True
                split += 1
                continue
            break
        unit = token[split:]
        if split == 0 or not unit.isascii() or not unit.isalpha():
            return None
        number = token[:split]
        for index in range(len(number)):
            if number[index] == ".":
                continue
            hung = number[index:] + unit
            if font.getlength(hung) <= max_width:
                head = number[:index]
                lines = LayoutEngine._wrap_chars(head, font, max_width) if head else []
                lines.append(hung)
                return lines
        return None

    @staticmethod
    def _wrap_chars(text: str, font: ImageFont.ImageFont, max_width: int) -> list[str]:
        lines: list[str] = []
        cur = ""
        for char in text:
            if font.getlength(cur + char) <= max_width:
                cur += char
                continue
            moved = LayoutEngine._rebreak_for_punctuation(cur, char, font, max_width)
            if moved is not None:
                head, cur = moved
                if head:
                    lines.append(head)
                continue
            if cur:
                lines.append(cur)
            cur = char
        if cur:
            lines.append(cur)
        return lines

    @staticmethod
    def _wrap_words(text: str, font: ImageFont.ImageFont, max_width: int) -> list[str]:
        lines: list[str] = []
        cur = ""
        for word in text.split(" "):
            candidate = word if not cur else f"{cur} {word}"
            if font.getlength(candidate) <= max_width:
                cur = candidate
                continue
            if cur:
                lines.append(cur)
            if font.getlength(word) <= max_width:
                cur = word
            else:
                broken = LayoutEngine._wrap_clock(word, font, max_width)
                if broken is None:
                    broken = LayoutEngine._wrap_grouped_number(word, font, max_width)
                if broken is None:
                    broken = LayoutEngine._wrap_number_unit(word, font, max_width)
                if broken is None:
                    broken = LayoutEngine._wrap_date(word, font, max_width)
                if broken is None:
                    broken = LayoutEngine._wrap_numeric_expression(word, font, max_width)
                if broken is None:
                    broken = LayoutEngine._wrap_range(word, font, max_width)
                if broken is None:
                    broken = LayoutEngine._wrap_chars(word, font, max_width)
                lines.extend(broken)
                cur = ""
        if cur:
            lines.append(cur)
        return lines
