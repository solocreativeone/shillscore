"""Pillow-based price chart renderer with verdict stamp and CoinGecko attribution."""

from __future__ import annotations

import io
import math
from datetime import datetime, timezone
from typing import Sequence

from PIL import Image, ImageDraw, ImageFont

from shillscore.coingecko import OHLCVCandle
from shillscore.rules import Verdict

CHART_WIDTH = 800
CHART_HEIGHT = 460
HEADER_HEIGHT = 58
FOOTER_HEIGHT = 40
PLOT_LEFT = 24
PLOT_RIGHT = 700
PLOT_TOP = HEADER_HEIGHT + 16
PLOT_BOTTOM = CHART_HEIGHT - FOOTER_HEIGHT - 34

BG_COLOR = (15, 23, 42, 255)
PLOT_BG_COLOR = (17, 26, 46, 255)
FOOTER_BG_COLOR = (11, 17, 32, 255)
GRID_COLOR = (30, 41, 59, 255)
BORDER_COLOR = (51, 65, 85, 255)
TEXT_PRIMARY = (241, 245, 249, 255)
TEXT_MUTED = (148, 163, 184, 255)
UP_COLOR = (34, 197, 94, 255)
DOWN_COLOR = (239, 68, 68, 255)
LINE_COLOR = (56, 189, 248, 220)

_STAMP_COLORS: dict[Verdict, tuple[int, int, int]] = {
    "PASS": (34, 197, 94),
    "CAUTION": (245, 158, 11),
    "AVOID": (239, 68, 68),
}


def _load_font(size: int) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    """Load a Pillow font at the requested size without requiring external font files."""
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        for candidate in (
            "DejaVuSans-Bold.ttf",
            "DejaVuSans.ttf",
            "/system/fonts/Roboto-Regular.ttf",
        ):
            try:
                return ImageFont.truetype(candidate, size=size)
            except OSError:
                continue
        return ImageFont.load_default()


def _text_size(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.ImageFont | ImageFont.FreeTypeFont,
) -> tuple[int, int]:
    bbox = draw.textbbox((0, 0), text, font=font)
    return int(bbox[2] - bbox[0]), int(bbox[3] - bbox[1])


def _fmt_chart_price(price: float) -> str:
    if price >= 1000:
        return f"${price:,.0f}"
    if price >= 1.0:
        return f"${price:,.3f}"
    if price >= 0.0001:
        return f"${price:.6f}"
    return f"${price:.9f}".rstrip("0").rstrip(".")


def _fmt_time(ts: int) -> str:
    dt = datetime.fromtimestamp(ts, tz=timezone.utc)
    return dt.strftime("%m-%d %H:%M")


def _draw_verdict_stamp(img: Image.Image, verdict: Verdict) -> Image.Image:
    """Composite a large, semi-transparent verdict stamp over the chart plot area."""
    rgb = _STAMP_COLORS.get(verdict, (148, 163, 184))
    stamp_font = _load_font(64)

    probe = Image.new("RGBA", (10, 10), (0, 0, 0, 0))
    probe_draw = ImageDraw.Draw(probe, "RGBA")
    text_w, text_h = _text_size(probe_draw, verdict, stamp_font)

    pad_x = 34
    pad_y = 18
    badge_w = text_w + pad_x * 2
    badge_h = text_h + pad_y * 2

    badge = Image.new("RGBA", (badge_w, badge_h), (0, 0, 0, 0))
    bdraw = ImageDraw.Draw(badge, "RGBA")
    bdraw.rounded_rectangle(
        (2, 2, badge_w - 3, badge_h - 3),
        radius=16,
        fill=(*rgb, 28),
        outline=(*rgb, 115),
        width=4,
    )
    bbox = bdraw.textbbox((0, 0), verdict, font=stamp_font)
    tx = (badge_w - (bbox[2] - bbox[0])) // 2 - bbox[0]
    ty = (badge_h - (bbox[3] - bbox[1])) // 2 - bbox[1]
    bdraw.text((tx, ty), verdict, font=stamp_font, fill=(*rgb, 115))

    resample = getattr(getattr(Image, "Resampling", Image), "BICUBIC")
    rotated = badge.rotate(14, resample=resample, expand=True)

    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    center_x = (PLOT_LEFT + PLOT_RIGHT) // 2
    center_y = (PLOT_TOP + PLOT_BOTTOM) // 2
    overlay.paste(
        rotated,
        (center_x - rotated.width // 2, center_y - rotated.height // 2),
        rotated,
    )
    return Image.alpha_composite(img, overlay)


def render_price_chart(
    candles: Sequence[OHLCVCandle],
    *,
    verdict: Verdict,
    symbol: str | None,
    pool_name: str | None,
    token_address: str,
    price_change_24h_pct: float | None = None,
) -> bytes | None:
    """Render a PNG price chart with a verdict stamp and CoinGecko attribution footer."""
    ordered = sorted(candles, key=lambda c: c.timestamp)
    if len(ordered) < 2:
        return None

    img = Image.new("RGBA", (CHART_WIDTH, CHART_HEIGHT), BG_COLOR)
    draw = ImageDraw.Draw(img, "RGBA")

    font_title = _load_font(20)
    font_sub = _load_font(13)
    font_axis = _load_font(12)
    font_footer = _load_font(14)

    # Header: token/pool title on left, latest price + change on right.
    label_sym = (symbol or token_address[:6]).strip()
    title_text = f"{label_sym}  |  {pool_name}" if pool_name else label_sym
    draw.text((PLOT_LEFT, 12), title_text, font=font_title, fill=TEXT_PRIMARY)

    span_hours = max(1, round((ordered[-1].timestamp - ordered[0].timestamp) / 3600))
    draw.text(
        (PLOT_LEFT, 37),
        f"Primary Pool OHLC ({span_hours}h window, USD)",
        font=font_sub,
        fill=TEXT_MUTED,
    )

    last_close = ordered[-1].close
    price_str = _fmt_chart_price(last_close)
    pw, ph = _text_size(draw, price_str, font_title)
    right_edge = CHART_WIDTH - 24

    if price_change_24h_pct is not None and math.isfinite(price_change_24h_pct):
        sign = "+" if price_change_24h_pct >= 0 else ""
        change_color = UP_COLOR if price_change_24h_pct >= 0 else DOWN_COLOR
        pct_str = f"Pool 24h {sign}{price_change_24h_pct:.1f}%"
        cw, ch = _text_size(draw, pct_str, font_sub)
        gap = 8
        draw.text((right_edge - cw - gap - pw, 12), price_str, font=font_title, fill=TEXT_PRIMARY)
        draw.text(
            (right_edge - cw, 12 + max(0, (ph - ch) // 2)),
            pct_str,
            font=font_sub,
            fill=change_color,
        )
    else:
        draw.text((right_edge - pw, 12), price_str, font=font_title, fill=TEXT_PRIMARY)

    # Plot background and border.
    draw.rectangle((PLOT_LEFT, PLOT_TOP, PLOT_RIGHT, PLOT_BOTTOM), fill=PLOT_BG_COLOR, outline=BORDER_COLOR)

    lows = [c.low for c in ordered]
    highs = [c.high for c in ordered]
    min_price = min(lows)
    max_price = max(highs)
    if max_price <= min_price:
        pad = max(min_price * 0.05, 1e-12)
        min_price -= pad
        max_price += pad
    else:
        pad = (max_price - min_price) * 0.08
        min_price = max(0.0, min_price - pad)
        max_price += pad

    price_span = max(max_price - min_price, 1e-12)
    plot_w = PLOT_RIGHT - PLOT_LEFT
    plot_h = PLOT_BOTTOM - PLOT_TOP

    def y_for(price: float) -> float:
        norm = (price - min_price) / price_span
        return PLOT_BOTTOM - norm * plot_h

    # Horizontal gridlines and right-side price ticks.
    for step in range(5):
        frac = step / 4.0
        y = PLOT_BOTTOM - frac * plot_h
        price_tick = min_price + frac * price_span
        draw.line((PLOT_LEFT + 1, y, PLOT_RIGHT - 1, y), fill=GRID_COLOR, width=1)
        tick_label = _fmt_chart_price(price_tick)
        _, th = _text_size(draw, tick_label, font_axis)
        draw.text((PLOT_RIGHT + 8, y - th / 2), tick_label, font=font_axis, fill=TEXT_MUTED)

    # Vertical time gridlines and bottom timestamps (start, mid, end).
    count = len(ordered)
    for idx in (0, count // 2, count - 1):
        x = PLOT_LEFT + 10 + (idx / max(1, count - 1)) * (plot_w - 20)
        draw.line((x, PLOT_TOP + 1, x, PLOT_BOTTOM - 1), fill=GRID_COLOR, width=1)
        tlabel = _fmt_time(ordered[idx].timestamp)
        tw, _ = _text_size(draw, tlabel, font_axis)
        tx = max(PLOT_LEFT, min(PLOT_RIGHT - tw, x - tw / 2))
        draw.text((tx, PLOT_BOTTOM + 7), tlabel, font=font_axis, fill=TEXT_MUTED)

    # Draw candlesticks + subtle close trend line.
    candle_slot = (plot_w - 20) / max(1, count)
    body_half_w = max(1.0, min(6.0, candle_slot * 0.32))
    close_points: list[tuple[float, float]] = []

    for i, c in enumerate(ordered):
        cx = PLOT_LEFT + 10 + (i / max(1, count - 1)) * (plot_w - 20)
        color = UP_COLOR if c.close >= c.open else DOWN_COLOR
        y_high = y_for(c.high)
        y_low = y_for(c.low)
        y_open = y_for(c.open)
        y_close = y_for(c.close)

        draw.line((cx, y_high, cx, y_low), fill=color, width=1)
        top_y = min(y_open, y_close)
        bot_y = max(y_open, y_close)
        if bot_y - top_y < 1.5:
            bot_y = top_y + 1.5
        draw.rectangle(
            (cx - body_half_w, top_y, cx + body_half_w, bot_y),
            fill=color,
        )
        close_points.append((cx, y_close))

    if len(close_points) >= 2:
        draw.line(close_points, fill=LINE_COLOR, width=2)

    # Large semi-transparent verdict stamp over the chart.
    img = _draw_verdict_stamp(img, verdict)
    draw = ImageDraw.Draw(img, "RGBA")

    # Footer strip below the chart with CoinGecko API attribution.
    footer_y = CHART_HEIGHT - FOOTER_HEIGHT
    draw.rectangle((0, footer_y, CHART_WIDTH, CHART_HEIGHT), fill=FOOTER_BG_COLOR)
    draw.line((0, footer_y, CHART_WIDTH, footer_y), fill=BORDER_COLOR, width=1)

    attr_text = "Data by CoinGecko API"
    aw, ah = _text_size(draw, attr_text, font_footer)
    draw.text(
        (PLOT_LEFT, footer_y + (FOOTER_HEIGHT - ah) // 2 - 1),
        attr_text,
        font=font_footer,
        fill=TEXT_PRIMARY,
    )
    url_text = "coingecko.com"
    uw, uh = _text_size(draw, url_text, font_axis)
    draw.text(
        (CHART_WIDTH - 24 - uw, footer_y + (FOOTER_HEIGHT - uh) // 2 - 1),
        url_text,
        font=font_axis,
        fill=TEXT_MUTED,
    )

    out = io.BytesIO()
    img.convert("RGB").save(out, format="PNG")
    return out.getvalue()
