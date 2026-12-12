"""Tests for Pillow price chart rendering, verdict stamp, and attribution footer."""

import io

from PIL import Image

from shillscore.chart import CHART_HEIGHT, CHART_WIDTH, render_price_chart
from shillscore.coingecko import OHLCVCandle


def _sample_candles() -> list[OHLCVCandle]:
    base_ts = 1765411200
    return [
        OHLCVCandle(base_ts + 900 * 3, 1.08, 1.15, 1.05, 1.12, 4200.0),
        OHLCVCandle(base_ts, 1.00, 1.05, 0.98, 1.03, 1500.0),
        OHLCVCandle(base_ts + 900 * 2, 1.01, 1.10, 1.00, 1.08, 3100.0),
        OHLCVCandle(base_ts + 900 * 1, 1.03, 1.06, 0.99, 1.01, 2200.0),
    ]


def test_render_price_chart_requires_at_least_two_candles():
    assert render_price_chart(
        [],
        verdict="PASS",
        symbol="BONK",
        pool_name="BONK / SOL",
        token_address="DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263",
    ) is None

    single = [_sample_candles()[0]]
    assert render_price_chart(
        single,
        verdict="PASS",
        symbol="BONK",
        pool_name="BONK / SOL",
        token_address="DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263",
    ) is None


def test_chart_pool_percent_is_labelled_and_hidden_when_missing(monkeypatch):
    from PIL import ImageDraw

    drawn_text: list[str] = []
    original_text = ImageDraw.ImageDraw.text

    def capture_text(self, xy, text, *args, **kwargs):
        drawn_text.append(str(text))
        return original_text(self, xy, text, *args, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", capture_text)
    candles = _sample_candles()

    render_price_chart(
        candles,
        verdict="PASS",
        symbol="BONK",
        pool_name="BONK / SOL",
        token_address="DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263",
        price_change_24h_pct=-12.5,
    )
    assert "Pool 24h -12.5%" in drawn_text

    drawn_text.clear()
    render_price_chart(
        candles,
        verdict="PASS",
        symbol="BONK",
        pool_name="BONK / SOL",
        token_address="DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263",
    )
    assert not any(text.endswith("%)") for text in drawn_text)


def test_render_price_chart_all_verdicts_and_edge_cases():
    candles = _sample_candles()
    for verdict in ("PASS", "CAUTION", "AVOID"):
        png = render_price_chart(
            candles,
            verdict=verdict,
            symbol="BONK",
            pool_name="BONK / SOL",
            token_address="DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263",
        )
        assert png is not None
        assert png.startswith(b"\x89PNG\r\n\x1a\n")
        with Image.open(io.BytesIO(png)) as img:
            assert img.size == (CHART_WIDTH, CHART_HEIGHT)

    # Flat prices & tiny memecoin prices should render without ZeroDivisionError
    flat_tiny = [
        OHLCVCandle(1765411200, 0.00000012, 0.00000012, 0.00000012, 0.00000012, 0.0),
        OHLCVCandle(1765412100, 0.00000012, 0.00000012, 0.00000012, 0.00000012, 0.0),
    ]
    png_flat = render_price_chart(
        flat_tiny,
        verdict="CAUTION",
        symbol=None,
        pool_name=None,
        token_address="DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263",
    )
    assert png_flat is not None
    assert png_flat.startswith(b"\x89PNG\r\n\x1a\n")
