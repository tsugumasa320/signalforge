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

    # Each chart must have a distinct div id.
    for div_id in (
        "research-long-chart",
        "research-equity-chart",
        "research-bear-chart",
        "research-regime-cost-chart",
    ):
        assert f'id="{div_id}"' in html

    # Risk/efficiency metrics columns & dark theme styling.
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
