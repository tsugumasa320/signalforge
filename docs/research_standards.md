# 検証の共通ルール

すべてのバックテスト・フォワード結果に、次の2つを必ず出す（2026-12-05 から）。

- **シャープレシオ**：日次の資産リターンの平均÷標準偏差×√252（無リスク金利0%）。前半・後半も出す。
- **プロフィットファクター（PF）**：確定取引の総利益÷総損失。取引の区切りがない指数系は日次損益ベースで出し、
  どちらの基準かを明記する。

実装は `signalforge.research.index_anomalies` の `metrics()`（Sharpe・日次PFを常に含む）と `trade_stats()`（取引PF・勝率・平均利益/平均損失）。
新しい検証モジュールはこの2つを使い、結果JSONと研究ページの表に載せる。フォワード口座の表にもPFとSharpeを表示している
（Sharpeは観測20日以上で表示）。

あわせて守ること：条件と合格基準は結果を見る前に固定する／翌日始値で約定／月次時点ユニバース／コスト2倍の感応度／
上位3銘柄除外／前半・後半の両方で確認。

## イザナミ形式のレポート

各案の詳しい成績は `scripts/izanami_report.py` で作る（`--part index|stocks|ml` → `--merge`）。
結果は `data/published/izanami_reports.json` に、イザナミの結果概要に当たる約50項目（勝率・平均利益/損失・期待値・
最大連勝/連敗・平均保有期間・最大DDの日付と期間・最長DD など）、通年レポート（年ごとの利益率・PF・勝率・取引回数・最大DD、
加えてSharpe）、月別利益率、月末資産、保有期間別・銘柄別・収益率分布、取引一覧（BNF型・低位株）を出す。
計算は `src/signalforge/research/izanami_report.py`。最大含み損・未約定回数は日次の建玉データが要るので未対応。

## ロバスト性の評価（2026-12-05 制定）

1段目（前後半とも期待値>0・PF>1・Sharpeが1321超え）を通った戦略に、次の3項目を当てはめる（`signalforge.research.robustness`、
`scripts/verify_robustness.py`）。3つすべて満たしたら「ロバスト」。
1. **PBO < 0.5**：Bailey, Borwein, López de Prado, Zhu (2017) "The Probability of Backtest Overfitting", Journal of Computational Finance 20(4)。
   条件をずらした全組み合わせの日次損益を16ブロックに分けた CSCV。同じ論文の「損失確率」も参考に載せる。
2. **DSR ≥ 0.95**：Bailey & López de Prado (2014) "The Deflated Sharpe Ratio", Journal of Portfolio Management 40(5)。
   N は記録した試行の総数（多めに数える）。
3. **損益分岐コスト ≥ 片道0.3%**：文献の基準ではなく、小型株の売買コストの見積もり。
条件をずらした成績の表（台地か山か）は判定に使わず説明として載せる。試行の数は毎回記録し、研究ページに出す。
結果は `data/published/robustness_verification.json`、ブラウザでは研究ページの「戦略エクスプローラー」（research/explorer.html）。

## 検証期間（2026-12-05 変更）

検証は**直近10年（2016-12-01〜）**で行う（古い相場は今と性質が違うため）。前半は〜2020-12-31、後半は2021-01-01〜。
あわせて、`build_pit_members` の不具合（索引の時刻単位が秒のとき常に最新月の売買代金でユニバースを選んでいた＝先読み）を修正し、
2026-12-05 以前に出した「売買代金上位300」土台の資金ありの検証結果はすべて取り直した。
