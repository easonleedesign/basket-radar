#!/bin/bash
# 本週菜籃雷達 — macOS 每日自動存檔排程安裝（launchd）
#
# 做什麼：每天 13:00 與 23:00 自動執行 fetch_archive.py --daily，
# 接著跑 analyze.py 更新排行榜 JSON；輸出寫入 archive.log。
# 官方更新排程約 6/8/10/11/12/22 時，13:00 與 23:00 抓的是完整資料。
#
# 用法（在 fetch_archive.py 所在資料夾）：
#   bash setup_schedule_mac.sh          # 安裝並立即試跑一次
#   bash setup_schedule_mac.sh remove   # 移除排程
#
# 注意：Mac 睡眠時 launchd 會在喚醒後補跑；關機期間錯過的由 --daily
# 抓近 4 日覆寫補齊，冪等不重複。

set -euo pipefail

LABEL="com.basketradar.archive"
PLIST="${HOME}/Library/LaunchAgents/${LABEL}.plist"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PYTHON_BIN="$(command -v python3)"
LOG="${SCRIPT_DIR}/archive.log"

if [ "${1:-}" = "remove" ]; then
  launchctl unload "${PLIST}" 2>/dev/null || true
  rm -f "${PLIST}"
  echo "已移除排程 ${LABEL}"
  exit 0
fi

for f in fetch_archive.py analyze.py; do
  if [ ! -f "${SCRIPT_DIR}/${f}" ]; then
    echo "找不到 ${SCRIPT_DIR}/${f}，請把本腳本放在與 fetch_archive.py 相同資料夾再跑。" >&2
    exit 1
  fi
done

mkdir -p "${HOME}/Library/LaunchAgents" "${SCRIPT_DIR}/data"

cat > "${SCRIPT_DIR}/run_daily.sh" <<EOF
#!/bin/bash
cd "${SCRIPT_DIR}"
echo "=== \$(date '+%Y-%m-%d %H:%M:%S') 每日存檔開始 ==="
"${PYTHON_BIN}" fetch_archive.py --daily
"${PYTHON_BIN}" analyze.py --top 15 > data/latest_rankings.md
echo "=== 完成 ==="
EOF
chmod +x "${SCRIPT_DIR}/run_daily.sh"

cat > "${PLIST}" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>${LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/bash</string>
    <string>${SCRIPT_DIR}/run_daily.sh</string>
  </array>
  <key>StartCalendarInterval</key>
  <array>
    <dict><key>Hour</key><integer>13</integer><key>Minute</key><integer>0</integer></dict>
    <dict><key>Hour</key><integer>23</integer><key>Minute</key><integer>0</integer></dict>
  </array>
  <key>StandardOutPath</key>
  <string>${LOG}</string>
  <key>StandardErrorPath</key>
  <string>${LOG}</string>
</dict>
</plist>
EOF

launchctl unload "${PLIST}" 2>/dev/null || true
launchctl load "${PLIST}"
echo "排程已安裝：每天 13:00 與 23:00（${LABEL}）"
echo "Python：${PYTHON_BIN}"
echo "工作目錄：${SCRIPT_DIR}"
echo "Log：${LOG}"
echo ""
echo "立即試跑一次驗證..."
bash "${SCRIPT_DIR}/run_daily.sh" >> "${LOG}" 2>&1
echo "試跑完成，log 最後 15 行："
tail -n 15 "${LOG}"
echo ""
echo "確認排程存在：launchctl list | grep basketradar"
launchctl list | grep basketradar || echo "（未找到，請把以上輸出貼回來）"
