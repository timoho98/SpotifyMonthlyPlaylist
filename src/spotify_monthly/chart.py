"""Likes-per-month bar chart as inline SVG, built on the server. Pure."""

from collections.abc import Mapping
from html import escape

from .months import MONTH_NAMES, month_name

MONTHS_SHOWN = 36
WIDTH, HEIGHT = 720, 170
TOP, BOTTOM = 18, 22  # space for the max label and the year labels
SLOT = WIDTH / MONTHS_SHOWN
BAR = SLOT * 0.7


def last_months(current: str, count: int = MONTHS_SHOWN) -> list[str]:
    """`count` month keys ending at `current`, oldest first."""
    year, month = int(current[:4]), int(current[5:])
    keys = []
    for _ in range(count):
        keys.append(f"{year:04d}-{month:02d}")
        month -= 1
        if month == 0:
            year, month = year - 1, 12
    return keys[::-1]


def likes_chart_svg(counts_by_month: Mapping[str, int], current_month: str) -> str:
    months = last_months(current_month)
    peak = max((counts_by_month.get(m, 0) for m in months), default=0) or 1
    plot = HEIGHT - TOP - BOTTOM
    total = sum(counts_by_month.get(m, 0) for m in months)
    label = f"Liked songs per month, last {MONTHS_SHOWN} months: {total} songs in total"
    parts = [
        '<div class="chart-wrap">',
        f'<svg class="chart" viewBox="0 0 {WIDTH} {HEIGHT}" role="img" '
        f'aria-label="{escape(label)}" xmlns="http://www.w3.org/2000/svg">',
        f'<text class="chart-max" x="0" y="11">{peak if peak > 1 else ""}</text>',
        f'<line class="chart-axis" x1="0" x2="{WIDTH}" y1="{HEIGHT - BOTTOM}" '
        f'y2="{HEIGHT - BOTTOM}"/>',
    ]
    for i, month in enumerate(months):
        count = counts_by_month.get(month, 0)
        x = i * SLOT + (SLOT - BAR) / 2
        h = max(plot * count / peak, 1.5)  # zero months show as a thin baseline
        cls = "bar current" if month == current_month else ("bar" if count else "bar zero")
        noun = "song" if count == 1 else "songs"
        tip = escape(f"{month_name(month)}: {count} {noun}")
        # Each month is a focusable group with a full-height hit area, so short
        # bars are easy to hover or tap; static/chart.js shows data-tip.
        parts.append(
            f'<g class="slot" tabindex="0" data-tip="{tip}" aria-label="{tip}">'
            f'<rect class="hit" x="{i * SLOT:.1f}" y="0" width="{SLOT:.1f}" '
            f'height="{HEIGHT - BOTTOM}"/>'
            f'<rect class="{cls}" x="{x:.1f}" y="{HEIGHT - BOTTOM - h:.1f}" '
            f'width="{BAR:.1f}" height="{h:.1f}" rx="2"/></g>'
        )
        if month.endswith("-01") or i == 0:
            parts.append(
                f'<text class="chart-label" x="{x:.1f}" y="{HEIGHT - 6}">'
                f"{escape(MONTH_NAMES[int(month[5:]) - 1][:3])} {month[:4]}</text>"
            )
    parts.append('</svg><div class="chart-tip" role="status" hidden></div></div>')
    return "".join(parts)
