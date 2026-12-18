#!/bin/bash
cd "/Users/eason/Desktop/food_market"
echo "=== $(date '+%Y-%m-%d %H:%M:%S') 每日存檔開始 ==="
"/opt/anaconda3/bin/python3" fetch_archive.py --daily
"/opt/anaconda3/bin/python3" analyze.py --top 15 > data/latest_rankings.md
echo "=== 完成 ==="
