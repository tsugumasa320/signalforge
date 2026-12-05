"""Tests for research review static HTML export (charts and risk metrics)."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from signalforge.report import research_review


def test_export_research_review_includes_plotly_cdn_unique_divs_and_metrics(tmp_path: Path):
    path = research_review.export_research_review(tmp_path)
    assert path.exists()
    html = path.read_text(encoding="utf-8")

    # New format no longer includes Plotly charts - simplified verification results only
    # Check that basic structure is present
    assert "正しい方法による検証結果" in html
    assert "検証方法" in html
    assert "検証結果" in html
    assert "結論" in html
    assert "検証の限界" in html
    assert "削除した旧結果" in html
    
    # Check verified results are displayed
    assert "1321保有（配当込み）" in html
    assert "DUKE第2ステージ" in html
    assert "BNF型25日乖離率逆張り" in html
    assert "切替SMA200" in html
    assert "BB+RSI" in html
    assert "トレンド上位5" in html
    assert "BNFユニバース質フィルタ比較" in html
    assert "DUKEユニバース質フィルタ比較" in html
    assert "上位200" in html or "top200" in html or "上位100" in html
    
    # Check key metrics are shown
    assert "年率" in html
    assert "Sharpe" in html
    assert "最大DD" in html
    assert "OOS Sharpe" in html


def test_export_research_review_renders_explicit_sharpe_pf_and_equity_curves(tmp_path: Path):
    # New format: verified_results with explicit metrics
    doc = research_review.load_review()
    doc["verified_results"] = [
        {
            "strategy": "test_strategy",
            "strategy_label": "テスト戦略",
            "cagr_pct": 15.5,
            "sharpe": 1.42,
            "max_dd_pct": -25.0,
            "oos_sharpe": 1.85,
            "note": "テストノート"
        }
    ]

    with patch.object(research_review, "load_review", return_value=doc):
        path = research_review.export_research_review(tmp_path)

    html = path.read_text(encoding="utf-8")
    assert "1.42" in html  # Sharpe
    assert "1.85" in html  # OOS Sharpe
    assert "テスト戦略" in html
    assert "15.5%" in html or "+15.5%" in html  # CAGR


def test_lowvol_pit_section_shows_verdicts():
    from pathlib import Path

    from signalforge.report.research_review import _lowvol_pit_section

    html = _lowvol_pit_section(Path("data/published/lowvol_pit_verification.json"))
    assert "低ボラ＋モメンタムの事前登録検証" in html
    assert "不採用" in html and "✗" in html
    assert _lowvol_pit_section(Path("does/not/exist.json")) == ""


def test_strategy_batch_section_lists_verdicts():
    from pathlib import Path

    from signalforge.report.research_review import _strategy_batch_section

    html = _strategy_batch_section(Path("data/published/strategy_batch_20261205.json"))
    assert "アイデア一括検証" in html and "有望候補" in html and "不採用" in html
    assert html.index("有望候補") < html.index("不採用</span>")
