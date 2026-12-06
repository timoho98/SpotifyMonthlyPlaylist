import re

from spotify_monthly.chart import last_months, likes_chart_svg


def test_last_months_crosses_years():
    assert last_months("2026-02", 4) == ["2025-11", "2025-12", "2026-01", "2026-02"]
    assert len(last_months("2026-12")) == 36


def test_36_bars_with_current_month_highlighted():
    svg = likes_chart_svg({"2026-12": 5, "2026-11": 10, "2024-01": 1}, "2026-12")
    assert len(re.findall(r'class="bar[ "]', svg)) == 36
    assert len(re.findall(r'class="bar current"', svg)) == 1


def test_every_month_has_a_focusable_tooltip_with_its_count():
    svg = likes_chart_svg({"2026-12": 5, "2024-01": 1}, "2026-12")
    assert svg.count('class="slot" tabindex="0"') == 36
    assert svg.count('class="hit"') == 36
    assert 'data-tip="December &#x27;26: 5 songs"' in svg
    assert 'data-tip="January &#x27;24: 1 song"' in svg
    assert 'data-tip="November &#x27;26: 0 songs"' in svg
    assert '<div class="chart-tip" role="status" hidden></div>' in svg


def test_zero_months_are_a_thin_baseline():
    svg = likes_chart_svg({"2026-12": 3}, "2026-12")
    assert svg.count('class="bar zero"') == 35
    assert 'height="1.5"' in svg


def test_accessible_label_and_year_labels():
    svg = likes_chart_svg({"2026-12": 3, "2026-01": 2}, "2026-12")
    assert 'role="img"' in svg
    assert 'aria-label="Liked songs per month, last 36 months: 5 songs in total"' in svg
    assert ">Jan 2026<" in svg and ">Jan 2025<" in svg


def test_empty_chart():
    svg = likes_chart_svg({}, "2026-12")
    assert svg.count('class="bar zero"') == 35
    assert "0 songs in total" in svg
