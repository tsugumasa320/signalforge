"""Unified static site export — hub, paper, backtest comparison, strategy guides."""

from __future__ import annotations

from datetime import datetime, timezone
from functools import lru_cache
from html import escape
from pathlib import Path
from typing import Any

import pandas as pd

from signalforge.config import load_web_catalog
from signalforge.paper.diversified import list_diversified_paper_books
from signalforge.paper.diversified_specs import DIVERSIFIED_PAPER_SIMULATIONS
from signalforge.paper.matrix import PAPER_SIMULATIONS, STYLE_LABELS
from signalforge.report.charts import plot_strategy_comparison
from signalforge.report.metrics_ja import EXPECTANCY, PROFIT_FACTOR
from signalforge.report.static_dashboard import (
    diversified_paper_summary_row,
    export_diversified_paper_page,
    export_paper_page,
    paper_summary_row,
)
from signalforge.report.static_html import fig_to_html_block, wrap_page
from signalforge.report.strategy_guide_builder import resolve_strategy_guide, strategy_display_title
from signalforge.report.strategy_visuals import plot_strategy_demo


@lru_cache(maxsize=1)
def _tse_summary_doc() -> dict[str, Any]:
    """Live curated summary when experiment data exists locally, else the committed snapshot (CI)."""
    from signalforge.experiments.curation import build_published_summary, load_published_summary
    from signalforge.experiments.scan import scan_campaign_progress

    if scan_campaign_progress(fast=True).get("complete"):
        return build_published_summary()
    return load_published_summary()


def collect_tse_experiment_rows(*, top_n: int = 0) -> list[dict[str, Any]]:
    """Curated TSE campaign rows (duplicates merged, proxy BT hidden), ranked by 1-account return."""
    doc = _tse_summary_doc()
    rows: list[dict[str, Any]] = []
    for r in doc.get("rows") or []:
        sid = str(r.get("strategy_id") or "")
        if not sid:
            continue
        style = str(r.get("style") or "swing")
        port = r.get("portfolio") or {}
        rows.append(
            {
                "style": style,
                "strategy": sid,
                "style_label": STYLE_LABELS.get(style, style),
                "strategy_label": strategy_display_title(sid),
                "scope": "TSE3521·中央値",
                "expectancy_pct": r.get("expectancy_pct"),
                "profit_factor": r.get("profit_factor"),
                "win_rate": r.get("win_rate"),
                "total_trades": r.get("total_trades"),
                "max_drawdown_pct": r.get("max_drawdown_pct"),
                "n_tickers": r.get("n_tickers"),
                "aliases": r.get("aliases") or [],
                "portfolio_return_pct": port.get("total_return_pct"),
                "portfolio_is_pct": port.get("is_return_pct"),
                "portfolio_oos_pct": port.get("oos_return_pct"),
                "portfolio_dd_pct": port.get("max_drawdown_pct"),
            }
        )

    def _key(x: dict[str, Any]) -> tuple:
        pr = x.get("portfolio_return_pct")
        exp = x.get("expectancy_pct")
        return (pr is None, -(float(pr) if pr is not None else 0.0), -(float(exp) if exp is not None else -1e9))

    rows.sort(key=_key)
    return rows[:top_n] if top_n > 0 else rows


def tse_curation_note() -> str:
    doc = _tse_summary_doc()
    info = doc.get("curation") or {}
    params = doc.get("portfolio_params") or {}
    if not info:
        return ""
    rule = ""
    if params.get("entry_priority"):
        rule = (
            f"1口座列: ¥{float(params.get('initial_capital') or 0):,.0f} · 同時{params.get('max_positions')} · "
            f"売買代金 ≥ ¥{float(params.get('min_turnover_jpy') or 0) / 1e8:.0f}億 · "
            f"シグナル集中日（過去1年の上位{(1 - float(params.get('min_breadth_rank') or 0)) * 100:.0f}%）のみ · "
            f"売買代金順。前半=〜{params.get('oos_start', '2024-01-01')}、後半=以降。"
        )
    return (
        f"掲載 {info.get('n_visible')} / {info.get('n_input')} 戦略 — "
        f"同一結果の重複 {len(info.get('merged_duplicates') or [])} 件を統合、"
        f"代理BT・データ未取得 {len(info.get('hidden_untrusted') or [])} 件は非掲載。{rule}"
    )


def hub_guide_strategy_ids(tse_rows: list[dict[str, Any]], *, top_n: int = 40) -> list[str]:
    """Guides on Pages: forward matrix + top TSE strategies (not full harvest catalog)."""
    ids: set[str] = {spec.strategy for spec in DIVERSIFIED_PAPER_SIMULATIONS}
    for r in tse_rows[:top_n]:
        ids.add(str(r["strategy"]))
    return sorted(ids)


def _implemented_catalog_ids() -> list[str]:
    return sorted(
        str(s["id"])
        for s in load_web_catalog().get("strategies", [])
        if s.get("implemented") and s.get("id")
    )


def export_strategy_guide(output_dir: Path, strategy_key: str) -> Path:
    guide = resolve_strategy_guide(strategy_key)
    fig = plot_strategy_demo(strategy_key)
    chart_html = ""
    if fig is not None:
        chart_html = fig_to_html_block(fig, include_plotlyjs="cdn", div_id="strategy-demo")

    def _esc(text: object) -> str:
        return escape(str(text) if text is not None else "")

    def _list_items(items: list[str]) -> str:
        return "<ul class='compact'>" + "".join(f"<li>{_esc(i)}</li>" for i in items if i) + "</ul>"

    sell_block = ""
    if guide.get("signal_sell"):
        sell_block = f'<p class="negative"><strong>🔴 売り:</strong> {_esc(guide["signal_sell"])}</p>'
    else:
        sell_block = '<p class="muted">🔴 売りシグナル: なし（買い専用）</p>'

    params_html = _list_items([f"{k}: {v}" for k, v in guide["params"].items()])
    pros_html = _list_items(guide["pros"])
    cons_html = _list_items(guide["cons"])

    body = f"""
    <div class="info-box">{_esc(guide.get("summary"))}</div>
    <section><h2>考え方</h2><p>{_esc(guide.get("concept"))}</p></section>
    <div class="grid-2">
      <section><h2>🟢 買いシグナル</h2><p>{_esc(guide.get("signal_buy") or "—")}</p>{_list_items(guide["entry_long"])}</section>
      <section><h2>🔴 売りシグナル</h2>{sell_block}{_list_items(guide.get("entry_short", [])) if guide.get("entry_short") else ""}</section>
    </div>
    {chart_html}
    <div class="grid-2">
      <section><h2>🚪 イグジット</h2>{_list_items(guide["exit"])}</section>
      <section><h2>⚙️ パラメータ</h2>{params_html}</section>
    </div>
    <div class="grid-2">
      <section><h2>✅ 長所</h2>{pros_html}</section>
      <section><h2>⚠️ 短所</h2>{cons_html}</section>
    </div>
    <section><h2>🎯 向いている相場</h2><p>{_esc(guide.get("market"))}</p></section>
    <section><h2>💡 使い方</h2><p>{_esc(guide.get("tips"))}</p></section>
    """
    sources = guide.get("sources") or []
    if sources:
        src_items = []
        for src in sources[:30]:
            title = escape(str(src.get("title") or src.get("url") or "—"))
            url = src.get("url")
            if url:
                src_items.append(f'<li><a href="{escape(str(url))}">{title}</a></li>')
            else:
                src_items.append(f"<li>{title}</li>")
        body += f"<section><h2>参考ソース</h2><ul class='compact'>{''.join(src_items)}</ul></section>"

    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    html = wrap_page(
        title=f"戦略解説 — {guide['title']}",
        subtitle=f"{guide['style']}  |  キー: `{strategy_key}`",
        body=body,
        generated=generated,
        nav_active="guides",
        depth=1,
    )
    guide_dir = output_dir / "guide"
    guide_dir.mkdir(parents=True, exist_ok=True)
    path = guide_dir / f"{strategy_key}.html"
    path.write_text(html, encoding="utf-8")
    return path


def _intraday_table() -> str:
    from signalforge.experiments.intraday_campaign import intraday_result_rows
    from signalforge.report.strategy_guide_builder import strategy_display_title

    rows = intraday_result_rows()
    if not rows:
        return '<p class="muted">短期足の結果はまだありません。</p>'
    body = ""
    for row in rows:
        ret = row.get("median_return_pct")
        pf = row.get("median_profit_factor")
        trades = row.get("median_trades")
        try:
            ret_s = f"{float(ret):+.2f}%" if ret is not None else "—"
        except (TypeError, ValueError):
            ret_s = "—"
        try:
            pf_s = f"{float(pf):.2f}" if pf is not None else "—"
        except (TypeError, ValueError):
            pf_s = "—"
        trades_s = "—" if trades is None else f"{float(trades):.0f}"
        body += (
            "<tr>"
            f"<td>{escape(row['timeframe_label'])}</td>"
            f"<td>{escape(strategy_display_title(row['strategy_id']))}</td>"
            f"<td>{escape(row['status'])}</td>"
            f"<td>{escape(str(row.get('window') or '—'))}</td>"
            f"<td>{ret_s}</td>"
            f"<td>{pf_s}</td>"
            f"<td>{trades_s}</td>"
            "</tr>"
        )
    header = (
        "<tr><th>足</th><th>戦略</th><th>状態</th><th>期間</th>"
        "<th>中央リターン</th><th>中央PF</th><th>中央トレード数</th></tr>"
    )
    return f"<table><thead>{header}</thead><tbody>{body}</tbody></table>"


def _comparison_table(rows: list[dict], *, kind: str) -> str:
    if not rows:
        return '<p class="muted">データがありません。</p>'

    if kind == "paper":
        header = (
            "<tr><th>スタイル</th><th>戦略</th><th>評価額</th><th>リターン</th>"
            "<th>Win率</th><th>PF</th><th>トレード</th><th>詳細</th></tr>"
        )
        body = ""
        for r in rows:
            if r.get("error"):
                continue
            ret = float(r.get("total_return_pct", 0))
            ret_cls = "positive" if ret >= 0 else "negative"
            if r.get("currency") == "JPY":
                eq_s = f"¥{float(r.get('equity', 0)):,.0f}"
            else:
                eq_s = f"${float(r.get('equity', 0)):,.0f}"
            body += (
                "<tr>"
                f"<td>{escape(r.get('style_label', r.get('style', '')))}</td>"
                f"<td>{escape(r.get('strategy_label', r.get('strategy', '')))}</td>"
                f"<td>{eq_s}</td>"
                f'<td class="{ret_cls}">{ret:+.2f}%</td>'
                f"<td>{float(r.get('win_rate', 0)):.1%}</td>"
                f"<td>{float(r.get('profit_factor', 0)):.2f}</td>"
                f"<td>{r.get('total_trades', 0)}</td>"
                f'<td><a href="{escape(r.get("href", "#"))}">詳細</a></td>'
                "</tr>"
            )
    elif kind == "tse":
        header = (
            "<tr><th>戦略</th><th>1口座リターン</th><th>前半</th><th>後半</th><th>1口座DD</th>"
            f"<th>{escape(EXPECTANCY)}（中央値）</th><th>{escape(PROFIT_FACTOR)}</th><th>Win率</th>"
            "<th>取引数</th><th>同一結果</th><th>解説</th></tr>"
        )

        def _num(v: Any) -> float | None:
            return float(v) if v is not None and v == v else None

        def _pct_cell(v: Any, digits: int = 1) -> str:
            x = _num(v)
            if x is None:
                return "<td>—</td>"
            cls = "positive" if x > 0 else "negative" if x < 0 else ""
            return f'<td class="{cls}">{x:+.{digits}f}%</td>'

        body = ""
        for r in rows:
            strat = str(r.get("strategy") or "")
            pf = _num(r.get("profit_factor"))
            wr = _num(r.get("win_rate"))
            dd = _num(r.get("portfolio_dd_pct"))
            aliases = r.get("aliases") or []
            alias_s = (
                f"<span class='muted' title='{escape(', '.join(aliases))}'>他{len(aliases)}</span>" if aliases else ""
            )
            body += (
                "<tr>"
                f"<td>{escape(r.get('strategy_label', strat))}<br><span class='muted'>{escape(strat)}</span></td>"
                f"{_pct_cell(r.get('portfolio_return_pct'))}"
                f"{_pct_cell(r.get('portfolio_is_pct'))}"
                f"{_pct_cell(r.get('portfolio_oos_pct'))}"
                f"<td>{f'{dd:.1f}%' if dd is not None else '—'}</td>"
                f"{_pct_cell(r.get('expectancy_pct'), 3)}"
                f"<td>{f'{pf:.2f}' if pf is not None else '—'}</td>"
                f"<td>{f'{wr:.1%}' if wr is not None else '—'}</td>"
                f"<td>{r.get('total_trades', '—')}</td>"
                f"<td>{alias_s}</td>"
                f'<td><a href="guide/{escape(strat)}.html">解説</a></td>'
                "</tr>"
            )
    else:
        header = (
            "<tr><th>スタイル</th><th>戦略</th><th>スコープ</th><th>PF</th>"
            "<th>Win率</th><th>Sharpe</th><th>MaxDD</th><th>リターン</th><th>解説</th></tr>"
        )
        body = ""
        for r in rows:
            if r.get("error"):
                body += (
                    "<tr>"
                    f"<td>{escape(r.get('style_label', ''))}</td>"
                    f"<td>{escape(r.get('strategy_label', r.get('strategy', '')))}</td>"
                    f'<td colspan="7" class="muted">{escape(r.get("error", "エラー"))}</td>'
                    "</tr>"
                )
                continue
            ret = float(r.get("total_return_pct", 0))
            ret_cls = "positive" if ret >= 0 else "negative"
            strat = r.get("strategy", "")
            body += (
                "<tr>"
                f"<td>{escape(r.get('style_label', ''))}</td>"
                f"<td>{escape(r.get('strategy_label', strat))}</td>"
                f"<td><span class='badge'>{escape(r.get('scope', ''))}</span></td>"
                f"<td>{float(r.get('profit_factor', 0)):.2f}</td>"
                f"<td>{float(r.get('win_rate', 0)):.1%}</td>"
                f"<td>{float(r.get('sharpe', 0)):.2f}</td>"
                f"<td>{float(r.get('max_drawdown_pct', 0)):.2f}%</td>"
                f'<td class="{ret_cls}">{ret:+.2f}%</td>'
                f'<td><a href="guide/{escape(strat)}.html">解説</a></td>'
                "</tr>"
            )

    return f"<table><thead>{header}</thead><tbody>{body}</tbody></table>"


def export_hub(
    output_dir: Path,
    paper_rows: list[dict],
    backtest_rows: list[dict],
    diversified_rows: list[dict] | None = None,
) -> Path:
    from signalforge.report.research_review import review_banner
    from signalforge.report.forward_test_page import forward_equity_overview_html, summary_html
    guide_ids = sorted({r['strategy'] for r in diversified_rows or []})
    guide_links = "".join(
        f'<a href="guide/{k}.html">{escape(strategy_display_title(k))}</a> '
        for k in guide_ids[:40]
    )
    if len(guide_ids) > 40:
        guide_links += f'<span class="muted"> …他 {len(guide_ids) - 40} 件（guide/ 配下）</span>'

    body = f"""
    <div class="info-box" style="background: rgba(239, 68, 68, 0.12); border: 1px solid rgba(239, 68, 68, 0.35);">
      <strong>⚠️ 重要な更新</strong>
      <p>独立検証により、旧サイトの主要な成績（トレンド戦略の+360%、DUKE、BB+RSI、切替SMA200）はルックアヘッドバイアス・再現性の問題・少数銘柄依存のため無効と判明しました。</p>
      <p>フラット再検証では、<strong>1321/1306配当込み保有が最も安定</strong>（年率12.2%、Sharpe 0.66、最大DD -31%）という結論に至りました。</p>
      <p>本検証は研究目的で、投資助言ではありません。</p>
    </div>

    {review_banner()}

    <section id="paper"><span id="forward"></span>
      <h2>📈 フォワードテスト（参考値）</h2>
      <div class="info-box" style="background: rgba(234, 179, 8, 0.12); border: 1px solid rgba(234, 179, 8, 0.35);">
        <strong>⚠️ 注意</strong>
        <p>以下のフォワードテストは、ルックアヘッドバイアス・再現性問題のある研究成績に基づいて開始されたため、参考値としてのみ掲載します。</p>
        <p>今後は時点ユニバース・実手数料・イザナミ式約定の条件で再検証した戦略のみを推奨候補とします。</p>
      </div>
      <p>DUKE第2ステージ、BB下限＋RSI、RSI回復、上昇時DUKE・下落時BB＋RSIの一口座切替、日経225・TOPIXのETF保有を観測します。切替はSMA150・200・250の3定義で並行記録し、各口座は同値・判定不能時に現金です。</p>
      <p>各300万円で新規開始。登録後の判断・注文・約定を保存し、日足で仮想売買します。過去の研究リターンは引き継ぎません。</p>
      <p class="muted">GitHub Actionsで毎日20:17 JSTに更新予定。取引のない日は成績が進みません。配当・分配金を除いた価格ベースの比較です。</p>
      {summary_html()}
      {forward_equity_overview_html(depth=0)}
    </section>

    <section id="screen">
      <h2>🔍 長期上昇トレンド・スクリーニング</h2>
      <div class="info-box" style="background: rgba(239, 68, 68, 0.12); border: 1px solid rgba(239, 68, 68, 0.35);">
        <strong>⚠️ ルックアヘッドバイアス</strong>
        <p>旧サイトで掲載されていたトレンド戦略の+360%は、固定の現在上位300銘柄を使用したルックアヘッドバイアスによるものでした。</p>
        <p>月次時点ユニバース再選定によるフラット再検証（2008年〜、資金300万円、手数料0円、イザナミ式約定）では年率-2.9%となり、優位性は消失しました。</p>
      </div>
      <p class="muted">流動性上位ユニバースを採用ルールで全件ランキング。保有は上位5・等金額。</p>
      <p><a href="screen/trend.html">全銘柄ランキングを見る（参考値）→</a></p>
    </section>

    <section id="ai">
      <h2>AIトライアル</h2>
      <p class="muted">Brief / Score / Debate の参考意見（非自動売買）。`data/published/ai_*.json` を commit すると Pages に載る。</p>
      <p><a href="ai/index.html">AIトライアル結果を見る →</a></p>
    </section>

    <section id="guides"><h2>📚 売買ルール</h2>
      <p><a href="forward/duke_stage2.html">DUKE 第2ステージ</a> · <a href="forward/bb_rsi_120.html">BB下限＋RSI</a> · <a href="forward/rsi_recovery_120.html">RSI回復</a> · <a href="forward/duke_bull_bb_bear.html">切替 SMA200</a> · <a href="forward/duke_bull_bb_bear_sma150.html">切替 SMA150</a> · <a href="forward/duke_bull_bb_bear_sma250.html">切替 SMA250</a> · <a href="forward/nikkei_hold.html">日経225 ETF保有</a> · <a href="forward/topix_hold.html">TOPIX ETF保有</a></p>
    </section>
    """

    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    html = wrap_page(
        title="SignalForge Dashboard",
        subtitle="最新の検証状況 · フォワードテスト · 戦略解説",
        body=body,
        generated=generated,
        nav_active="hub",
        depth=0,
    )
    path = output_dir / "index.html"
    path.write_text(html, encoding="utf-8")
    return path


def export_guides_index(output_dir: Path, *, guide_ids: list[str] | None = None) -> Path:
    guide_ids = guide_ids if guide_ids is not None else _implemented_catalog_ids()
    links = "".join(
        f'<li><a href="{gid}.html">{escape(strategy_display_title(gid))}</a> '
        f'<span class="muted">({gid})</span></li>'
        for gid in guide_ids
    )
    body = f"<section><h1>戦略解説一覧</h1><ul class='compact'>{links}</ul></section>"
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    html = wrap_page(
        title="戦略解説一覧",
        subtitle=f"{len(guide_ids)} 戦略",
        body=body,
        generated=generated,
        nav_active="guides",
        depth=1,
    )
    guide_dir = output_dir / "guide"
    guide_dir.mkdir(parents=True, exist_ok=True)
    path = guide_dir / "index.html"
    path.write_text(html, encoding="utf-8")
    return path


def export_guides_only(output_dir: Path) -> Path:
    """Export strategy guide HTML only (fast CI / docs refresh)."""
    output_dir.mkdir(parents=True, exist_ok=True)
    for strategy_key in _implemented_catalog_ids():
        export_strategy_guide(output_dir, strategy_key)
    (output_dir / ".nojekyll").touch()
    return export_guides_index(output_dir)


def export_full_site(output_dir: Path, *, refresh: bool = False, guides_only: bool = False) -> Path:
    """Build complete GitHub Pages site."""
    if guides_only:
        return export_guides_only(output_dir)

    output_dir.mkdir(parents=True, exist_ok=True)
    for sub, keep_prefix in (("guide", None), ("paper", None)):
        d = output_dir / sub
        if not d.is_dir():
            continue
        for path in d.glob("*.html"):
            if keep_prefix and path.name.startswith(keep_prefix):
                continue
            path.unlink(missing_ok=True)

    # Replayed legacy books must not appear as append-only forward results.
    paper_rows, diversified_rows, backtest_rows = [], [], []
    export_guides_index(output_dir, guide_ids=[])
    from signalforge.report.forward_test_page import export_forward_pages
    export_forward_pages(output_dir)

    from signalforge.report.ai_page import export_ai_page
    from signalforge.report.trend_screen_page import export_trend_screen_page

    # 公開 JSON が無ければ作る。日次 CI では先に ranking を更新してから export する。
    export_trend_screen_page(output_dir, rebuild=False)
    export_ai_page(output_dir)
    from signalforge.report.research_review import export_research_review
    export_research_review(output_dir)

    hub = export_hub(output_dir, paper_rows, backtest_rows, diversified_rows)
    (output_dir / ".nojekyll").touch()
    return hub
