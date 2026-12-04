"""Tests for research review static HTML export (charts and risk metrics)."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from signalforge.report import research_review


def test_export_research_review_includes_plotly_cdn_unique_divs_and_metrics(tmp_path: Path):
    path = research_review.export_research_review(tmp_path)
    assert path.exists()
    html = path.read_text(encoding="utf-8")

    # Plotly CDN must be loaded exactly once so charts actually render on GitHub Pages.
    assert html.count("cdn.plot.ly/plotly") == 1

    # Each chart must have a distinct div id (12 charts across all sections).
    expected_divs = (
        "research-regime-ratio-chart",
        "research-long-chart",
        "research-risk-return-chart",
        "research-equity-chart",
        "research-regime-leaders-chart",
        "research-period-splits-chart",
        "research-bear-chart",
        "research-bear-exit-chart",
        "research-bear-breakout-chart",
        "research-regime-cost-chart",
        "research-recent-execution-chart",
        "research-sensitivity-chart",
    )
    for div_id in expected_divs:
        assert html.count(f'id="{div_id}"') == 1

    # KPI summary cards, risk/efficiency metrics columns, and dark theme styling.
    assert '<div class="metrics">' in html
    assert "カルマー比" in html
    assert "シャープレシオ" in html
    assert "<th>PF</th>" in html
    assert "rgba(15,23,42,0.55)" in html


def test_export_research_review_renders_explicit_sharpe_pf_and_equity_curves(tmp_path: Path):
    doc = research_review.load_review()
    doc["matched_comparison"]["whole_period"]["switch"]["sharpe"] = 1.42
    doc["matched_comparison"]["whole_period"]["switch"]["profit_factor"] = 1.85
    doc["matched_comparison"]["equity_curves"] = {
        "switch": {
            "label": "地合い切替 SMA200",
            "dates": ["2016-01-04", "2020-12-30", "2026-08-28"],
            "values": [3_000_000, 7_283_417, 13_678_699],
        }
    }

    with patch.object(research_review, "load_review", return_value=doc):
        path = research_review.export_research_review(tmp_path)

    html = path.read_text(encoding="utf-8")
    assert "1.42" in html
    assert "1.85" in html
    assert "2016-01-04" in html
    assert "13678699" in html
    assert "マイルストーン表示です" not in html
