# Discord Forward Notifications

SignalForge の全フォワード戦略を対象とした日次 Discord 通知システム。

## 概要

手動トレード向けに、全フォワード戦略のシグナルを Discord に自動通知します。

### 2段階通知システム

1. **引け前暫定通知（15:00 JST）**
   - 東証の引け（15:30）前にシグナルを通知
   - 利用可能な最新の日中データ（~14:55-15:00時点）を暫定終値として使用
   - 「暫定シグナル、終値で変わる可能性あり」と明記
   - 閾値付近のシグナル（RSI/BB/SMA/52週高値ブレイク）は反転の可能性を警告

2. **引け後確定通知（17:10 JST）**
   - Yahoo Finance のデータ反映を待ち、確定終値で再計算
   - 15:00 暫定版との差分のみを通知（追加・削除・変更）
   - 差分がなければ「変更なし」

### 対象戦略

すべてのフォワードテスト戦略を網羅:

- **DUKE 第2ステージ** (`duke_stage2`)
- **BB下限＋RSI** (`bb_rsi_120`)
- **200日線上のRSI回復** (`rsi_recovery_120`)
- **地合い切替 SMA150/200/250** (`duke_bull_bb_bear*`)
  - 現在の地合い状態（上昇/下落/同値）を表示
  - 地合い切替発生時は明示（次の寄付きで全売り）
- **1321/1306 ETF B&H** (`nikkei_hold`, `topix_hold`)
- **月次長期トレンド TOP5スクリーニング**
  - 月末のみ通知（月末判定日の翌営業日エントリー）

### 通知内容

各戦略について:
- **新規買い候補**: 資金・ポジション制約なしの全シグナル
- **売り・損切りシグナル**: 保有銘柄の exit/stop
- **主要パラメータ**: 損切り価格、120/252日出口、地合い状態

サイジングヒント:
- 仮想口座制約（3M JPY、最大5銘柄、同業種2まで、100株単位）を参考表示
- シグナルは制約なしで表示

その他:
- **ハートビート**: シグナルがない日も「本日のシグナルはありません」を送信
- **警告**: データ取得率 < 95%、実行失敗時は明示

## セットアップ

### 1. GitHub Secrets の設定

Cursor Dashboard → Cloud Agents → Secrets で以下を設定:

```
DISCORD_FORWARD_WEBHOOK_URL=https://discord.com/api/webhooks/YOUR_WEBHOOK_ID/YOUR_WEBHOOK_TOKEN
```

または既存の `DISCORD_WEBHOOK_URL` にフォールバック。

#### Discord Webhook の作成

1. Discord サーバーの設定 → 連携サービス → ウェブフック
2. 新しいウェブフックを作成
3. ウェブフック URL をコピー
4. GitHub Secrets に登録

### 2. ワークフロー有効化

`.github/workflows/daily-forward-discord.yml` が自動実行:

- **引け前**: 05:40 UTC (JST 14:40) 開始 → ~15:00 JST に Discord 到達
- **引け後**: 08:10 UTC (JST 17:10) 開始 → 差分通知

平日（月-金）のみ実行。日本の祝日は市場データがないため自動スキップ。

## 手動テスト

### dry-run（Discord に送信せず出力のみ）

```bash
# 引け前暫定通知のテスト
uv run python scripts/run_daily_forward_discord.py --mode provisional --dry-run

# 引け後確定通知のテスト（暫定版が保存されている必要あり）
uv run python scripts/run_daily_forward_discord.py --mode final --dry-run

# 特定日を指定
uv run python scripts/run_daily_forward_discord.py --mode provisional --dry-run --as-of 2026-12-03
```

### workflow_dispatch（GitHub Actions から手動実行）

1. GitHub → Actions → "Daily forward Discord notification"
2. "Run workflow" をクリック
3. オプションを選択:
   - `dry_run`: true にするとログ出力のみ（Discord に送信しない）
   - `as_of`: テスト用に日付を指定（空欄なら今日）
   - `mode`: `auto`（推奨）、`provisional`、`final`

## アーキテクチャ

### データフロー

**引け前暫定 (provisional)**:
1. 過去2年の日足データを取得（Yahoo Finance）
2. 本日のバーがなければ、日中リアルタイム見積もり（yfinance info API）を取得
3. 見積もり価格を暫定終値として本日バーを合成
4. 全戦略の候補を計算
5. 暫定状態を `data/discord_state/provisional_YYYY-MM-DD.json` に保存
6. Discord に通知

**引け後確定 (final)**:
1. 確定終値を含む日足データを取得
2. 全戦略の候補を計算
3. 保存済み暫定状態をロード
4. フィンガープリント（シグナル集合のハッシュ）で差分判定
5. 変更があれば差分を Discord に通知、なければ「変更なし」

### キャッシュ戦略

- OHLCV キャッシュ: 2年分の日足データ（Actions cache で共有）
- フォワードキャッシュ: `data/forward_cache/` に銘柄別 pickle
- 暫定状態: `data/discord_state/provisional_*.json`

### 月次スクリーニング統合

`signalforge.research.trend_screen.system.latest_signal_day()` で月末判定を行い、
その日のみ `load_targets()` で採用ルールのポートフォリオを取得。

## トラブルシューティング

### ワークフローが実行されない

- GitHub Actions のワークフロー設定が有効化されているか確認
- リポジトリの Settings → Actions → General → "Allow all actions" を確認

### Discord に通知が届かない

1. `DISCORD_FORWARD_WEBHOOK_URL` または `DISCORD_WEBHOOK_URL` が設定されているか確認
2. webhook URL が有効か確認（ブラウザで開くと "401: Unauthorized" が正常）
3. dry-run で出力を確認:
   ```bash
   uv run python scripts/run_daily_forward_discord.py --mode provisional --dry-run
   ```

### 引け前通知が 15:00 に届かない

- GitHub Actions の cron は数分遅延することがある
- ログで実際の実行時刻を確認:
  ```
  gh run list --workflow=daily-forward-discord.yml
  gh run view <RUN_ID> --log
  ```

### 市場休日の判定

データがない日は自動的にスキップ（ログに "market_closed" と記録）。
日本の祝日や年末年始は Yahoo Finance のデータがないため自動判定される。

## 開発・拡張

### テスト

```bash
uv run pytest tests/test_daily_forward_discord.py -v
```

### 新戦略の追加

1. `SPECS` に戦略を追加（`signalforge.paper.forward_test`）
2. `strategy_candidates()` にエントリーロジックを実装
3. 本スクリプトは自動的に全 `SPECS` を処理

### メッセージフォーマットのカスタマイズ

`build_provisional_message()` と `build_final_diff_message()` を編集。
Discord の制約:
- 1メッセージ 2000文字まで
- 自動チャンク分割あり（`_chunk_lines()`）

## 参照

- [引け前アラートの既存実装](.github/workflows/preclose-discord-alert.yml)（無効化済み、dry-run テスト用に残存）
- [フォワードテストの設計](forward_test.md)
- [月次スクリーニング](trend_screen.md)
