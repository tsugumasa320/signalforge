"""Publish only the current audited snapshot; never rank legacy experiment data."""
from __future__ import annotations

from datetime import datetime, timezone
from html import escape
import json
import math
from pathlib import Path
from typing import Any

import plotly.graph_objects as go

from signalforge.report.static_html import fig_to_html_block, wrap_page

SNAPSHOT = Path("data/published/research_review.json")
LABELS = {
    "duke_stage2": "DUKE 第2ステージ・5分割",
    "13210": "日経225 ETF保有",
    "13060": "TOPIX ETF保有",
    "pullback": "移動平均の押し目",
    "donchian20": "20日ドンチャン",
    "smooth_donchian": "改良ドンチャン",
}

STRATEGY_COLORS = {
    "duke_stage2": "#38bdf8",
    "bb_rsi_120": "#a855f7",
    "rsi_recovery_120": "#f472b6",
    "switch": "#22c55e",
    "1321_buy_hold": "#94a3b8",
    "13210": "#94a3b8",
    "13060": "#cbd5e1",
    "pullback": "#f59e0b",
    "donchian20": "#ef4444",
    "smooth_donchian": "#fb7185",
}

_DARK_LAYOUT: dict[str, Any] = {
    "template": "plotly_dark",
    "paper_bgcolor": "rgba(0,0,0,0)",
    "plot_bgcolor": "rgba(15,23,42,0.55)",
    "font": {"color": "#e2e8f0", "size": 12},
}


def load_review() -> dict[str, Any]:
    doc = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    if doc.get("schema_version") != 1 or doc.get("status") != "adoption_pending":
        raise ValueError("Unsupported research review; adoption requires explicit review")
    return doc


def _calmar(cagr_pct: float | None, max_dd_pct: float | None) -> float | None:
    if cagr_pct is None or max_dd_pct is None:
        return None
    dd = abs(float(max_dd_pct))
    if not math.isfinite(dd) or dd <= 1e-9 or not math.isfinite(float(cagr_pct)):
        return None
    return float(cagr_pct) / dd


def _fmt_ratio(value: float | None) -> str:
    if value is None:
        return "—"
    if math.isinf(value):
        return "∞"
    if not math.isfinite(value):
        return "—"
    return f"{value:.2f}"


def _fmt_pct(value: float | None, *, signed: bool = True) -> str:
    if value is None or not math.isfinite(float(value)):
        return "—"
    return f"{float(value):+.2f}%" if signed else f"{float(value):.2f}%"


def _ratio_cls(value: float | None, *, threshold: float = 0.0) -> str:
    if value is None or (not math.isfinite(value) and not math.isinf(value)):
        return ""
    if value > threshold:
        return "positive"
    if value < threshold:
        return "negative"
    return ""


def _compute_sharpe(returns_pct: list[float]) -> float | None:
    """Annualized Sharpe ratio from daily return series in percent (rf=0, ddof=1, sqrt(252))."""
    if len(returns_pct) < 2:
        return None
    decimals = [float(r) / 100.0 for r in returns_pct if math.isfinite(float(r))]
    if len(decimals) < 2:
        return None
    mean = sum(decimals) / len(decimals)
    var = sum((r - mean) ** 2 for r in decimals) / (len(decimals) - 1)
    std = math.sqrt(var)
    if not math.isfinite(std) or std <= 1e-12:
        return None
    return (mean / std) * math.sqrt(252.0)


def _metric_from_row(row: dict[str, Any], key: str) -> float | None:
    val = row.get(key)
    if val is None:
        return None
    try:
        num = float(val)
        return num if (math.isfinite(num) or math.isinf(num)) else None
    except (TypeError, ValueError):
        return None


def _build_long_results_chart(
    rows: list[dict[str, Any]],
    labels: dict[str, str],
    *,
    include_plotlyjs: bool | str = "cdn",
) -> str:
    """Build dark-theme grouped bar chart of cumulative return vs max drawdown."""
    if not rows:
        return ""

    names = [labels.get(r.get("case", r["strategy"]), r["strategy"]) for r in rows]
    returns = [float(r["return_pct"]) for r in rows]
    drawdowns = [float(r["max_dd_pct"]) for r in rows]
    bar_colors = [
        STRATEGY_COLORS.get(str(r.get("strategy", "")), "#38bdf8")
        for r in rows
    ]

    fig = go.Figure()
    fig.add_trace(
        go.Bar(
            name="累積リターン (%)",
            x=names,
            y=returns,
            marker=dict(color=bar_colors),
            text=[f"{v:+.1f}%" for v in returns],
            textposition="outside",
            hovertemplate="%{x}<br>累積リターン: %{y:+.2f}%<extra></extra>",
        )
    )
    fig.add_trace(
        go.Bar(
            name="最大下落率 (%)",
            x=names,
            y=drawdowns,
            marker=dict(color="rgba(239, 68, 68, 0.55)", line=dict(color="#ef4444", width=1)),
            text=[f"{v:.1f}%" for v in drawdowns],
            textposition="outside",
            hovertemplate="%{x}<br>最大下落率: %{y:.2f}%<extra></extra>",
        )
    )
    fig.add_hline(y=0, line_color="rgba(148,163,184,0.4)", line_width=1)
    fig.update_layout(
        **_DARK_LAYOUT,
        title="長期戦略比較（累積リターン vs 最大下落率）",
        barmode="group",
        xaxis=dict(gridcolor="rgba(148,163,184,0.12)"),
        yaxis=dict(title="%", gridcolor="rgba(148,163,184,0.15)"),
        height=420,
        margin=dict(l=64, r=24, t=48, b=80),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
    )
    return fig_to_html_block(fig, include_plotlyjs=include_plotlyjs, div_id="research-long-chart")


def _build_equity_curve_chart(
    matched_comparison: dict[str, Any],
    *,
    include_plotlyjs: bool | str = False,
) -> str:
    """Build equity trajectory chart.

    Uses full daily/periodic ``equity_curve`` series when present in the snapshot;
    otherwise plots milestone equity progression (initial -> 2016-2020 -> 2026-08)
    for switch vs 1321 buy-and-hold alongside regime-leader returns.
    """
    if not matched_comparison:
        return ""

    equity_curves = matched_comparison.get("equity_curves") or {}
    whole_period = matched_comparison.get("whole_period") or {}
    period_splits = matched_comparison.get("period_splits") or []
    account = matched_comparison.get("account") or {}
    initial_cash = float(account.get("initial_cash") or 3_000_000.0)
    period = matched_comparison.get("period") or {}
    start_label = str(period.get("start") or "2016-01-04")
    end_label = str(period.get("end") or "2026-08-28")

    fig = go.Figure()

    if equity_curves:
        for key, series in equity_curves.items():
            dates = series.get("dates") or []
            values = series.get("values") or []
            if not dates or not values:
                continue
            label = str(series.get("label") or key)
            color = STRATEGY_COLORS.get(key, "#38bdf8")
            dash = "dot" if "1321" in key else "solid"
            fig.add_trace(
                go.Scatter(
                    x=dates,
                    y=values,
                    mode="lines",
                    name=label,
                    line=dict(color=color, width=2.4, dash=dash),
                    hovertemplate=f"{escape(label)}<br>%{{x}}: ¥%{{y:,.0f}}<extra></extra>",
                )
            )
        title = "資産曲線（初期300万円からの評価額推移）"
    else:
        split_2016_2020 = next(
            (row for row in period_splits if row.get("window") == "2016_2020"),
            None,
        )
        sw_final = (whole_period.get("switch") or {}).get("final_equity")
        bh_final = (whole_period.get("1321_buy_hold") or {}).get("final_equity")
        if sw_final is None and bh_final is None:
            return ""

        x_points = [start_label]
        sw_y = [initial_cash]
        bh_y = [initial_cash]
        if split_2016_2020:
            x_points.append("2020-12-30（前半期末）")
            sw_y.append(float(split_2016_2020["switch"]["final_equity"]))
            bh_y.append(float(split_2016_2020["1321_buy_hold"]["final_equity"]))
        x_points.append(f"{end_label}（期末）")
        if sw_final is not None:
            sw_y.append(float(sw_final))
        if bh_final is not None:
            bh_y.append(float(bh_final))

        if len(sw_y) == len(x_points):
            fig.add_trace(
                go.Scatter(
                    x=x_points,
                    y=sw_y,
                    mode="lines+markers+text",
                    name="上昇DUKE・下落BB＋RSI切替",
                    line=dict(color=STRATEGY_COLORS["switch"], width=3),
                    marker=dict(size=9),
                    text=[f"¥{v/1e4:,.0f}万" for v in sw_y],
                    textposition="top center",
                    hovertemplate="地合い切替<br>%{x}: ¥%{y:,.0f}<extra></extra>",
                )
            )
        if len(bh_y) == len(x_points):
            fig.add_trace(
                go.Scatter(
                    x=x_points,
                    y=bh_y,
                    mode="lines+markers+text",
                    name="1321買い持ち",
                    line=dict(color=STRATEGY_COLORS["1321_buy_hold"], width=2.5, dash="dot"),
                    marker=dict(size=8),
                    text=[f"¥{v/1e4:,.0f}万" for v in bh_y],
                    textposition="bottom center",
                    hovertemplate="1321買い持ち<br>%{x}: ¥%{y:,.0f}<extra></extra>",
                )
            )
        title = "資産推移マイルストーン（初期300万円 → 前半期末 → 全期間期末）"

    fig.add_hline(
        y=initial_cash,
        line_dash="dash",
        line_color="rgba(148,163,184,0.35)",
        annotation_text="初期300万円",
        annotation_position="bottom right",
    )
    fig.update_layout(
        **_DARK_LAYOUT,
        title=title,
        xaxis=dict(gridcolor="rgba(148,163,184,0.12)"),
        yaxis=dict(
            title="評価額 (円)",
            tickformat=",.0f",
            tickprefix="¥",
            gridcolor="rgba(148,163,184,0.15)",
        ),
        height=400,
        margin=dict(l=88, r=24, t=52, b=56),
        hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
    )
    return fig_to_html_block(fig, include_plotlyjs=include_plotlyjs, div_id="research-equity-chart")


def _build_metrics_table(matched_comparison: dict[str, Any]) -> str:
    """Build detailed metrics table with CAGR, MaxDD, Calmar, Sharpe, and Profit Factor."""
    if not matched_comparison:
        return ""

    regime_leaders = matched_comparison.get("regime_leaders") or []
    whole_period = matched_comparison.get("whole_period") or {}
    if not regime_leaders and not whole_period:
        return ""

    rows: list[dict[str, Any]] = []
    for leader in regime_leaders:
        rows.append(
            {
                "strategy": f"{leader.get('regime', '')}：{leader.get('strategy', '')}",
                "return_pct": leader.get("return_pct"),
                "cagr_pct": leader.get("cagr_pct"),
                "max_dd_pct": leader.get("max_dd_pct"),
                "sharpe": _metric_from_row(leader, "sharpe"),
                "profit_factor": _metric_from_row(leader, "profit_factor"),
                "final_equity": leader.get("final_equity"),
                "closed_trades": leader.get("closed_trades"),
            }
        )
        bench = leader.get("benchmark") or {}
        if bench:
            rows.append(
                {
                    "strategy": f"{leader.get('regime', '')}：{bench.get('strategy', '')}（基準）",
                    "return_pct": bench.get("return_pct"),
                    "cagr_pct": bench.get("cagr_pct"),
                    "max_dd_pct": bench.get("max_dd_pct"),
                    "sharpe": _metric_from_row(bench, "sharpe"),
                    "profit_factor": _metric_from_row(bench, "profit_factor"),
                    "final_equity": bench.get("final_equity"),
                    "closed_trades": bench.get("closed_trades"),
                }
            )

    if whole_period.get("switch"):
        sw = whole_period["switch"]
        rows.append(
            {
                "strategy": "地合い切替 SMA200（全期間）",
                "return_pct": sw.get("return_pct"),
                "cagr_pct": sw.get("cagr_pct"),
                "max_dd_pct": sw.get("max_dd_pct"),
                "sharpe": _metric_from_row(sw, "sharpe"),
                "profit_factor": _metric_from_row(sw, "profit_factor"),
                "final_equity": sw.get("final_equity"),
                "closed_trades": sw.get("closed_trades"),
            }
        )

    if whole_period.get("1321_buy_hold"):
        idx = whole_period["1321_buy_hold"]
        rows.append(
            {
                "strategy": "1321買い持ち（全期間）",
                "return_pct": idx.get("return_pct"),
                "cagr_pct": idx.get("cagr_pct"),
                "max_dd_pct": idx.get("max_dd_pct"),
                "sharpe": _metric_from_row(idx, "sharpe"),
                "profit_factor": _metric_from_row(idx, "profit_factor"),
                "final_equity": idx.get("final_equity"),
                "closed_trades": idx.get("closed_trades"),
            }
        )

    has_sharpe = any(r["sharpe"] is not None for r in rows)
    has_pf = any(r["profit_factor"] is not None for r in rows)

    table_rows = []
    for row in rows:
        calmar = _calmar(row.get("cagr_pct"), row.get("max_dd_pct"))
        sharpe = row["sharpe"]
        pf = row["profit_factor"]
        ret_cls = _ratio_cls(row.get("return_pct"), threshold=0.0)
        calmar_cls = _ratio_cls(calmar, threshold=0.5)
        sharpe_cls = _ratio_cls(sharpe, threshold=0.0)
        pf_cls = _ratio_cls(pf, threshold=1.0)
        eq = row.get("final_equity")
        eq_str = f"¥{float(eq):,.0f}" if eq is not None else "—"
        trades = row.get("closed_trades")
        trades_str = f"{int(trades):,}" if trades is not None else "—"
        table_rows.append(
            "<tr>"
            f"<td>{escape(str(row['strategy']))}</td>"
            f"<td class=\"{ret_cls}\">{_fmt_pct(row.get('return_pct'))}</td>"
            f"<td>{_fmt_pct(row.get('cagr_pct'))}</td>"
            f"<td class=\"negative\">{_fmt_pct(row.get('max_dd_pct'), signed=False)}</td>"
            f"<td class=\"{calmar_cls}\">{_fmt_ratio(calmar)}</td>"
            f"<td class=\"{sharpe_cls}\">{_fmt_ratio(sharpe)}</td>"
            f"<td class=\"{pf_cls}\">{_fmt_ratio(pf)}</td>"
            f"<td>{eq_str}</td>"
            f"<td>{trades_str}</td>"
            "</tr>"
        )

    missing_notes = []
    if not has_sharpe or not has_pf:
        missing_notes.append(
            "※ 現在の公開スナップショット（research_review.json）には日次評価額系列と個別決済損益が未収録のため、"
            "シャープレシオ・プロフィットファクターは「—」表示です（代わりに年率÷最大下落率のカルマー比を表示しています。"
            "元データ再集計でスナップショットに値が追加されると自動表示されます）。"
        )
    if not matched_comparison.get("equity_curves"):
        missing_notes.append(
            "※ 資産推移グラフは公開スナップショット内の前半期末（2020年）および全期間期末の評価額を結んだマイルストーン表示です"
            "（日次資産曲線はフォワードテスト側で閲覧できます）。"
        )
    note_html = "".join(f'<p class="muted">{escape(n)}</p>' for n in missing_notes)

    return (
        "<h3>リスク・効率指標サマリー</h3>"
        '<div style="overflow-x:auto"><table><thead><tr>'
        "<th>戦略</th><th>累積リターン</th><th>年率 (CAGR)</th><th>最大下落率</th>"
        "<th>カルマー比</th><th>シャープレシオ</th><th>PF</th><th>期末評価額</th><th>決済数</th>"
        "</tr></thead><tbody>"
        + "".join(table_rows)
        + "</tbody></table></div>"
        + note_html
    )


def _build_bear_chart(
    results: list[dict[str, Any]],
    *,
    include_plotlyjs: bool | str = False,
) -> str:
    if not results:
        return ""
    fig = go.Figure()
    names = [str(r["strategy"]) for r in results]
    returns = [float(r["return_pct"]) for r in results]
    drawdowns = [float(r["max_dd_pct"]) for r in results]
    colors = ["#a855f7", "#94a3b8", "#64748b", "#ef4444"][: len(results)]
    fig.add_trace(
        go.Bar(
            name="累積リターン (%)",
            x=names,
            y=returns,
            marker=dict(color=colors),
            text=[f"{v:+.1f}%" for v in returns],
            textposition="outside",
            hovertemplate="%{x}<br>累積リターン: %{y:+.2f}%<extra></extra>",
        )
    )
    fig.add_trace(
        go.Bar(
            name="最大下落率 (%)",
            x=names,
            y=drawdowns,
            marker=dict(color="rgba(239, 68, 68, 0.55)", line=dict(color="#ef4444", width=1)),
            text=[f"{v:.1f}%" for v in drawdowns],
            textposition="outside",
            hovertemplate="%{x}<br>最大下落率: %{y:.2f}%<extra></extra>",
        )
    )
    fig.add_hline(y=0, line_color="rgba(148,163,184,0.4)", line_width=1)
    fig.update_layout(
        **_DARK_LAYOUT,
        title="下落局面の戦略比較（累積リターン vs 最大下落率）",
        barmode="group",
        xaxis=dict(gridcolor="rgba(148,163,184,0.12)"),
        yaxis=dict(title="%", gridcolor="rgba(148,163,184,0.15)"),
        height=380,
        margin=dict(l=64, r=24, t=48, b=80),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
    )
    return fig_to_html_block(fig, include_plotlyjs=include_plotlyjs, div_id="research-bear-chart")


def _build_regime_cost_chart(
    study: dict[str, Any],
    *,
    include_plotlyjs: bool | str = False,
) -> str:
    thresholds = study.get("long_thresholds") or []
    bench = study.get("benchmark_costs") or []
    if not thresholds:
        return ""
    x_labels = ["通常コスト (1x)", "コスト2倍 (2x)", "コスト3倍 (3x)"]
    fig = go.Figure()
    palette = {150: "#14b8a6", 200: "#22c55e", 250: "#f59e0b"}
    for row in thresholds:
        ma = int(row["ma_sessions"])
        ys = [float(row["cost_1x"]), float(row["cost_2x"]), float(row["cost_3x"])]
        fig.add_trace(
            go.Scatter(
                x=x_labels,
                y=ys,
                mode="lines+markers+text",
                name=f"地合い切替 SMA{ma}",
                line=dict(color=palette.get(ma, "#38bdf8"), width=2.5),
                marker=dict(size=8),
                text=[f"{v:+.0f}%" for v in ys],
                textposition="top center",
                hovertemplate=f"SMA{ma}<br>%{{x}}: %{{y:+.2f}}%<extra></extra>",
            )
        )
    if len(bench) >= 3:
        ys = [float(bench[0]), float(bench[1]), float(bench[2])]
        fig.add_trace(
            go.Scatter(
                x=x_labels,
                y=ys,
                mode="lines+markers",
                name="1321買い持ち",
                line=dict(color="#94a3b8", width=2, dash="dot"),
                marker=dict(size=7),
                hovertemplate="1321買い持ち<br>%{x}: %{y:+.2f}%<extra></extra>",
            )
        )
    fig.update_layout(
        **_DARK_LAYOUT,
        title="地合い切替 SMA150/200/250 コスト感度比較",
        xaxis=dict(gridcolor="rgba(148,163,184,0.12)"),
        yaxis=dict(title="累積リターン (%)", gridcolor="rgba(148,163,184,0.15)"),
        height=360,
        margin=dict(l=64, r=24, t=48, b=48),
        hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
    )
    return fig_to_html_block(
        fig, include_plotlyjs=include_plotlyjs, div_id="research-regime-cost-chart"
    )


def review_banner(depth: int = 0) -> str:
    d = load_review()
    prefix = "../" * depth
    return (
        '<section id="research-review"><h2>最新の検証状況</h2>'
        f"<p><strong>{escape(d['headline'])}</strong></p>"
        f"<p>監査日：{escape(d['review_date'])}。旧実験値の掲載を終了し、修正後の参考結果を掲載しています。</p>"
        f'<p><a href="{prefix}research/index.html">最新の比較・修正内容・残る課題を見る →</a></p></section>'
    )


def _table(rows: list[dict[str, Any]], labels: dict[str, str]) -> str:
    cells = "".join(
        "<tr>"
        f"<td>{escape(labels.get(r.get('case', r['strategy']), r['strategy']))}</td>"
        f"<td class=\"{_ratio_cls(r.get('return_pct'))}\">{r['return_pct']:+.2f}%</td>"
        f"<td>{r['cagr_pct']:+.2f}%</td>"
        f"<td class=\"negative\">{r['max_dd_pct']:.2f}%</td>"
        f"<td>{_fmt_ratio(_calmar(r.get('cagr_pct'), r.get('max_dd_pct')))}</td>"
        f"<td>{_fmt_ratio(_metric_from_row(r, 'sharpe'))}</td>"
        f"<td>{_fmt_ratio(_metric_from_row(r, 'profit_factor'))}</td>"
        "</tr>"
        for r in rows
    )
    return (
        '<div style="overflow-x:auto"><table><thead><tr>'
        "<th>条件</th><th>累積リターン</th><th>年率</th><th>最大下落率</th>"
        "<th>カルマー比</th><th>シャープレシオ</th><th>PF</th>"
        "</tr></thead><tbody>"
        + cells
        + "</tbody></table></div>"
    )


def _bear_market_section(study: dict[str, Any] | None, *, include_plotlyjs: bool | str = False) -> str:
    if not study:
        return ""
    bear_chart = _build_bear_chart(study.get("results") or [], include_plotlyjs=include_plotlyjs)
    result_rows = "".join(
        f"<tr><td>{escape(row['strategy'])}</td><td>{row['return_pct']:+.2f}%</td>"
        f"<td>{row['max_dd_pct']:.2f}%</td><td>¥{row['final_equity_jpy']:,.0f}</td></tr>"
        for row in study["results"]
    )
    cost_rows = "".join(
        f"<tr><td>{row['cost_multiple']}倍</td><td>{row['return_pct']:+.2f}%</td>"
        f"<td>{row['max_dd_pct']:.2f}%</td></tr>"
        for row in study["cost_sensitivity"]
    )

    def exit_cells(row: dict[str, Any], multiple: int) -> str:
        result = row["costs"].get(str(multiple))
        if result is None:
            return "<td>—</td><td>—</td>"
        return f"<td>{result['return_pct']:+.2f}%</td><td>{result['max_dd_pct']:.2f}%</td>"

    exit_rows = "".join(
        f"<tr><td>{escape(row['rule'])}</td>{exit_cells(row, 1)}{exit_cells(row, 2)}"
        f"{exit_cells(row, 3)}<td>{row['closed_trades']}</td></tr>"
        for row in study.get("exit_sensitivity", [])
    )
    breakout = study.get("new_high_breakout", {})
    breakout_cost_rows = "".join(
        f"<tr><td>{row['cost_multiple']}倍</td><td>{row['return_pct']:+.2f}%</td>"
        f"<td>{row['max_dd_pct']:.2f}%</td><td>¥{row['final_equity_jpy']:,.0f}</td></tr>"
        for row in breakout.get("results", [])
    )
    breakout_comparators = "".join(
        f"<tr><td>{escape(row['strategy'])}</td><td>{row['return_pct']:+.2f}%</td>"
        f"<td>{row['max_dd_pct']:.2f}%</td><td>{row['buys']}</td>"
        f"<td>{row['mean_invested_pct']:.1f}%</td></tr>"
        for row in breakout.get("comparators", [])
    )
    breakout_rules = "".join(
        f"<li><strong>{escape(label)}:</strong> {escape(value)}</li>"
        for label, value in (
            ("買い条件", breakout.get("rules", {}).get("entry", "")),
            ("銘柄選択・資金配分", breakout.get("rules", {}).get("selection", "")),
            ("売却条件", breakout.get("rules", {}).get("exit", "")),
        )
        if value
    )
    rules = "".join(
        f"<li><strong>{escape(label)}:</strong> {escape(value)}</li>"
        for label, value in (
            ("買い候補", study["rules"]["entry"]),
            ("銘柄選択・資金配分", study["rules"]["selection"]),
            ("売却・損切り", study["rules"]["exit"]),
        )
    )
    limitations = "".join(f"<li>{escape(note)}</li>" for note in study["limitations"])
    sample = study["sample"]
    return f"""<section><h2>下落局面の追加検証</h2>
    <p>{escape(study['period']['start'])}〜{escape(study['period']['end'])}。日経225 ETF（1321）が200日線を下回る間の売買を検証しました。下回ったのは{sample['below_200_sessions']:,}/{sample['sessions']:,}営業日、区間は{sample['below_200_periods']}回です。</p>
    <div class="info-box"><strong>候補: BB下限＋RSIの反発買い</strong><p>{escape(study['status'])}</p></div>
    {bear_chart}
    <div style="overflow-x:auto"><table><thead><tr><th>条件</th><th>累積リターン</th><th>最大下落率</th><th>期末資産（300万円開始）</th></tr></thead><tbody>{result_rows}</tbody></table></div>
    <p>BB案は2σです（20日ボリンジャー下限）。固定利食い目標はありません。指数が200日線を回復した翌営業日、保有120営業日到達、または2ATRの損切りで手仕舞います。</p>
    <ul>{rules}</ul>
    <h3>売買コストを増やした感度</h3>
    <div style="overflow-x:auto"><table><thead><tr><th>通常コストに対する倍率</th><th>累積リターン</th><th>最大下落率</th></tr></thead><tbody>{cost_rows}</tbody></table></div>
    <h3>利食いルールの比較</h3>
    <p>入口・2ATR損切り・120営業日上限・指数200日線回復時の退出を揃えて比較しました。固定利食いなし案と、20日中心線回復・RSI50上抜け・+1ATR/+2ATR目標を比較しています。</p>
    <div style="overflow-x:auto"><table><thead><tr><th>退出ルール</th><th colspan="2">通常コスト</th><th colspan="2">コスト2倍</th><th colspan="2">コスト3倍</th><th>売買回数</th></tr><tr><th></th><th>累積リターン</th><th>最大下落率</th><th>累積リターン</th><th>最大下落率</th><th>累積リターン</th><th>最大下落率</th><th></th></tr></thead><tbody>{exit_rows}</tbody></table></div>
    <p>通常コストではRSI50上抜けが固定利食いなしをわずかに上回りましたが、売買回数が増え、コスト2倍・3倍では下回りました。今回の探索結果だけでは採用せず、フォワード口座にも登録していません。</p>
    <h3>下落中の52週高値ブレイク</h3>
    <p>指数が200日線下でも、個別株が強い状態で252営業日高値を更新するルールを検証しました。52週高値を使う既存のDUKE第2ステージ、20日Donchianとは入口・出口条件が異なるため、以下は参考比較です。</p>
    <ul>{breakout_rules}</ul>
    <div style="overflow-x:auto"><table><thead><tr><th>52週高値＋相対強度案のコスト倍率</th><th>累積リターン</th><th>最大下落率</th><th>期末資産</th></tr></thead><tbody>{breakout_cost_rows}</tbody></table></div>
    <div style="overflow-x:auto"><table><thead><tr><th>参考比較（各戦略の元の退出設定）</th><th>累積リターン</th><th>最大下落率</th><th>買い注文</th><th>平均投資比率</th></tr></thead><tbody>{breakout_comparators}</tbody></table></div>
    <p>新規案は通常コストでも大きくマイナスで、コストを増やすとさらに悪化しました。今回の条件では採用しません。比較対象とは保有期間・退出設定が異なり、現存銘柄の調整後価格を使う探索結果です。</p>
    <p>20営業日以上続いた下落区間は{sample['episodes_20plus_sessions']}回（最長{sample['longest_episode_sessions']}営業日）。BB案がプラスだったのは{sample['bb_profitable_episodes']}回、1321の下落局面保有を上回ったのは{sample['bb_episodes_beating_1321']}回です。</p>
    <ul>{limitations}</ul>
    <p class="muted">BB下落ルール単体と地合い切替口座は別の比較です。最新のフォワード登録状況は下の地合い切替欄を参照してください。</p></section>"""


def _regime_switch_section(study: dict[str, Any] | None, *, include_plotlyjs: bool | str = False) -> str:
    if not study:
        return ""
    cost_chart = _build_regime_cost_chart(study, include_plotlyjs=include_plotlyjs)
    rows = "".join(
        f"<tr><td>SMA{row['ma_sessions']}</td><td>{row['cost_1x']:+.2f}%</td>"
        f"<td>{row['cost_2x']:+.2f}%</td><td>{row['cost_3x']:+.2f}%</td>"
        f"<td>{row['max_dd_1x']:.2f}%</td></tr>"
        for row in study["long_thresholds"]
    )
    lot_rows = "".join(
        f"<tr><td>{escape(row['case'])}</td><td>{row['return_pct']:+.2f}%</td>"
        f"<td>{row['max_dd_pct']:.2f}%</td><td>{row['buys']}</td><td>{row['closed_trades']}</td></tr>"
        for row in study["recent_execution"]
    )
    variants = "".join(f"<li>{escape(value)}</li>" for value in study["forward"]["variants"])
    limitations = "".join(f"<li>{escape(value)}</li>" for value in study["limitations"])
    sample = study["recent_regime_sessions"]
    return f"""<section><h2>上昇・下落の一口座切替</h2>
    <p>上昇局面はDUKE第2ステージ、下落局面はBB下限＋RSI、線と同値・判定不能の日は現金とする固定案を比較しました。評価区間は{escape(study['period']['start'])}〜{escape(study['period']['end'])}です。</p>
    <p>長期の保存Yahooデータでは、SMA150/200/250で結果が大きく動きました。これは過去期間内の感応度で、最大値のSMA150を採用する根拠にはしません。</p>
    {cost_chart}
    <div style="overflow-x:auto"><table><thead><tr><th>地合い判定</th><th>通常コスト</th><th>コスト2倍</th><th>コスト3倍</th><th>通常コスト最大下落率</th></tr></thead><tbody>{rows}</tbody></table></div>
    <p>同条件の1321買い持ちは、通常・2倍・3倍コストでそれぞれ {study['benchmark_costs'][0]:+.2f}%・{study['benchmark_costs'][1]:+.2f}%・{study['benchmark_costs'][2]:+.2f}% でした。全て端株・調整後価格・現存銘柄を使った探索結果です。</p>
    <h3>100株単位・月次銘柄マスターでの直近確認</h3>
    <p>{escape(study['recent_period']['start'])}〜{escape(study['recent_period']['end'])}。この期間は200日線より上{sample['bull']:,}日、下回った日は{sample['bear']:,}日でした。BB下落戦略は売買がなく、下落成績は未確認です。</p>
    <div style="overflow-x:auto"><table><thead><tr><th>条件</th><th>累積リターン</th><th>最大下落率</th><th>買い注文</th><th>決済</th></tr></thead><tbody>{lot_rows}</tbody></table></div>
    <h3>フォワード登録</h3><p>{escape(study['forward']['status'])}</p><ul>{variants}</ul>
    <ul>{limitations}</ul></section>"""


def _matched_regime_section(
    study: dict[str, Any] | None, *, include_plotlyjs: bool | str = False
) -> str:
    if not study:
        return ""

    equity_chart = _build_equity_curve_chart(study, include_plotlyjs=include_plotlyjs)
    metrics_table = _build_metrics_table(study)

    regime_rows = "".join(
        f"<tr><td>{escape(row['regime'])}：{escape(row['strategy'])}</td>"
        f"<td>{row['return_pct']:+.2f}%</td><td>{row['max_dd_pct']:.2f}%</td>"
        f"<td>{escape(row['benchmark']['strategy'])}</td>"
        f"<td>{row['benchmark']['return_pct']:+.2f}%</td>"
        f"<td>{row['benchmark']['max_dd_pct']:.2f}%</td></tr>"
        for row in study["regime_leaders"]
    )
    switch = study["whole_period"]["switch"]
    index = study["whole_period"]["1321_buy_hold"]
    whole_rows = (
        f"<tr><td>上昇DUKE・下落BB＋RSI切替</td><td>{switch['return_pct']:+.2f}%</td>"
        f"<td>{switch['cagr_pct']:+.2f}%</td><td>{switch['max_dd_pct']:.2f}%</td>"
        f"<td>¥{switch['final_equity']:,.0f}</td></tr>"
        f"<tr><td>1321買い持ち</td><td>{index['return_pct']:+.2f}%</td>"
        f"<td>{index['cagr_pct']:+.2f}%</td><td>{index['max_dd_pct']:.2f}%</td>"
        f"<td>¥{index['final_equity']:,.0f}</td></tr>"
    )
    cost_rows = "".join(
        f"<tr><td>{row['cost_multiple']}倍</td>"
        f"<td>{row['switch']['return_pct']:+.2f}%</td>"
        f"<td>{row['1321_buy_hold']['return_pct']:+.2f}%</td></tr>"
        for row in study["cost_sensitivity"]
    )
    window_labels = {"2016_2020": "2016〜2020", "2021_2026": "2021〜2026年8月"}
    split_rows = "".join(
        f"<tr><td>{window_labels.get(row['window'], escape(row['window']))}</td>"
        f"<td>{row['switch']['return_pct']:+.2f}%</td>"
        f"<td>{row['1321_buy_hold']['return_pct']:+.2f}%</td></tr>"
        for row in study["period_splits"]
    )
    limits = "".join(f"<li>{escape(note)}</li>" for note in study["limitations"])
    sessions = study["sessions"]
    account = study["account"]
    fee = account["fee_each_side"] * 100
    slip = account["slippage_each_side"] * 100
    parity = study.get("engine_parity", {})
    parity_note = (
        "DUKE・BB単独にした場合、注文と日次残高が共通シミュレーターに一致しました。"
        if parity.get("duke") and parity.get("bb")
        else "注文・日次残高の照合が完了していません。"
    )
    return f"""<section><h2>同じ条件での地合い別比較</h2>
    <p>{escape(study['period']['start'])}〜{escape(study['period']['end'])}。保存済み日足の{study['universe_size']:,}銘柄を使い、200日線より上を上昇、下を下落と判定しました（上昇{sessions['bull_sessions']:,}日・下落{sessions['bear_sessions']:,}日）。</p>
    <p>初期資金¥{account['initial_cash']:,.0f}、最大{account['max_positions']}銘柄、1銘柄{account['per_name_planned_weight']*100:.0f}%まで、同業種最大{account['sector_limit']}銘柄。シグナルは引け後、翌始値で売買し、片道手数料{fee:.3f}%・滑り{slip:.3f}%を適用。DUKEは5分割、売買代金は5億円の代理条件です。</p>
    {equity_chart}
    {metrics_table}
    <h3>局面別成績</h3>
    <p>該当する地合いだけ売買し、他の期間は現金にした口座の結果です。</p>
    <div style="overflow-x:auto"><table><thead><tr><th>局面・戦略</th><th>累積リターン</th><th>最大下落率</th><th>同局面の基準</th><th>基準リターン</th><th>基準最大下落率</th></tr></thead><tbody>{regime_rows}</tbody></table></div>
    <h3>全期間を一口座で切り替えた結果</h3>
    <div style="overflow-x:auto"><table><thead><tr><th>条件</th><th>累積リターン</th><th>年率</th><th>最大下落率</th><th>期末評価額</th></tr></thead><tbody>{whole_rows}</tbody></table></div>
    <p>通常コストでは切替案が上回りましたが、コスト2倍・3倍では1321買い持ちを下回ります。</p>
    <div style="overflow-x:auto"><table><thead><tr><th>通常コストに対する倍率</th><th>切替</th><th>1321買い持ち</th></tr></thead><tbody>{cost_rows}</tbody></table></div>
    <h3>期間を分けた比較</h3>
    <div style="overflow-x:auto"><table><thead><tr><th>期間</th><th>切替</th><th>1321買い持ち</th></tr></thead><tbody>{split_rows}</tbody></table></div>
    <p>{parity_note} ただし調整後価格・端数株による探索用の成績で、実運用の優位性は確認できていません。実際の100株単位による短期確認は下の「地合い切替」欄に分けて掲載します。</p>
    <ul>{limits}</ul></section>"""


def export_research_review(output_dir: Path) -> Path:
    d = load_review()
    notes = "".join(f"<li>{escape(n)}</li>" for n in d["limitations"])

    # Load plotly.js from CDN once on the first chart that renders.
    long_chart = _build_long_results_chart(
        d.get("long_results", []), LABELS, include_plotlyjs="cdn"
    )
    js_loaded = bool(long_chart)

    matched_section = _matched_regime_section(
        d.get("matched_comparison"),
        include_plotlyjs=False if js_loaded else "cdn",
    )
    js_loaded = js_loaded or ('id="research-equity-chart"' in matched_section)

    bear_section = _bear_market_section(
        d.get("bear_market"),
        include_plotlyjs=False if js_loaded else "cdn",
    )
    js_loaded = js_loaded or ('id="research-bear-chart"' in bear_section)

    regime_section = _regime_switch_section(
        d.get("regime_switch"),
        include_plotlyjs=False if js_loaded else "cdn",
    )

    body = f"""<section><h1>最新の戦略検証</h1><p>監査日：{escape(d['review_date'])}</p>
    <div class="info-box"><strong>{escape(d['headline'])}</strong><p>実運用の推奨順位ではありません。指数を上回る再現性は未確認です。</p></div></section>
    <section><h2>修正後の長期比較 — 参考値</h2><p>{escape(d['period']['start'])}〜{escape(d['period']['end'])}・保存済み個別株{d['stock_count']:,}銘柄</p><p>{escape(d['method'])}</p>
    <ul>{notes}</ul>
    {long_chart}
    {_table(d['long_results'], LABELS)}</section>
    {matched_section}
    {bear_section}
    {regime_section}
    <section><h2>今回修正した問題</h2><p>{escape(d['fix'])}</p><p>修正前の数値は掲載していません。成績の上昇だけでは信頼性が確認されたことにはなりません。</p></section>
    <section><h2>利益が少数銘柄に偏っていないか</h2><p>事後的に利益上位の銘柄を除いて再計算した感度分析です。将来使える銘柄選定ルールではなく、この結果だけで戦略を否定するものでもありません。</p>
    {_table(d['sensitivity'], {'baseline': 'DUKE・修正後', 'without_top1': '利益最大の1銘柄を除外', 'without_top3': '利益上位3銘柄を除外'})}</section>
    <section><h2>100株単位と端数購入は別の結果になる</h2><p>{escape(d['recent_period'])}。同じ生株価・当時の月次マスター・戦略で数量条件だけを変更。長期表とはデータ・計算条件が異なります。</p>
    {_table(d['recent_units'], {'raw_price_board_lots': '100株単位', 'raw_price_fractional': '端数購入を許可'})}</section>
    <section><h2>フォワードテストの状況</h2><p>{escape(d['paper_note'])}</p><p><a href="../index.html#paper">フォワード成績を見る</a></p></section>
    <p class="muted">監査結果はフォワードテストの成績とは別に更新します。<a href="snapshot.json">公開用スナップショットと出典ハッシュ</a></p>"""
    directory = output_dir / "research"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "snapshot.json").write_text(
        json.dumps(d, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    path = directory / "index.html"
    path.write_text(
        wrap_page(
            title="最新の検証状況 — SignalForge",
            subtitle="採用判断は保留・長期成績は参考研究",
            body=body,
            generated=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            nav_active="research",
            depth=1,
        ),
        encoding="utf-8",
    )
    return path
