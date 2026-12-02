#!/usr/bin/env bash
# macOS launchd に平日 15:00 JST の引け前 Discord 通知ジョブを登録（GitHub Actions 遅延を回避）
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
mkdir -p "$ROOT/data/logs"
PLIST_SRC="$ROOT/scripts/com.signalforge.preclose-alert.plist"
PLIST_DST="$HOME/Library/LaunchAgents/com.signalforge.preclose-alert.plist"
sed "s|REPLACE_WITH_REPO|$ROOT|g" "$PLIST_SRC" > "$PLIST_DST"
launchctl unload "$PLIST_DST" 2>/dev/null || true
launchctl load "$PLIST_DST"
echo "Loaded: $PLIST_DST"
echo "ログ: $ROOT/data/logs/preclose_alert.log"
echo "手動テスト: uv run python scripts/run_preclose_alert.py --dry-run"
echo "即時実行: launchctl start com.signalforge.preclose-alert"
