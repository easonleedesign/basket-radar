#!/usr/bin/env python3
"""
本週菜籃雷達 — 便宜指數與漲跌警示計算原型

讀取 fetch_archive.py 存入的 SQLite，計算：
  - 品項日價格：跨市場交易量加權平均價
  - 便宜指數：近 7 日加權均價 ÷ 基準期（近7日之前至多 90 日）日價格中位數
  - 週漲跌：近 7 日 vs 前 7 日
  - 輸出本週便宜榜、漲價警示榜（Markdown + JSON）

篩選原則（避免小量異常價主導排名）：
  - 排除休市列、價格 0、品名為「其他」等非具體品項
  - 近 7 日總交易量 >= 20,000 公斤、基準期交易日 >= 20 天才進排行榜
  - 價格異常列（平均價 > 1,000 元/公斤）排除並計數回報

用法：
  python3 analyze.py                 # 讀 data/basket_radar.db，輸出排行榜
  python3 analyze.py --top 15        # 每榜顯示 15 名
  python3 analyze.py --self-test     # 合成資料自我測試
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import statistics
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

DB_PATH = Path(__file__).parent / "data" / "basket_radar.db"
OUT_JSON = Path(__file__).parent / "data" / "weekly_rankings.json"

# 讀取時再歸一一次（舊存檔可能未套新別名）
EXTRA_ALIASES = {"包心白": "大白菜", "包心白菜": "大白菜", "甘藍": "高麗菜",
                 "蕹菜": "空心菜", "胡瓜": "小黃瓜", "花胡瓜": "小黃瓜",
                 "甘薯": "地瓜", "蘿蔔": "白蘿蔔", "胡蘿蔔": "紅蘿蔔",
                 "番石榴": "芭樂", "青江白菜": "青江菜"}
EXCLUDE_CROPS = {"其他", "休市", ""}
# 花卉品項（非食用）排除；2026-12-15 實跑發現非洲菊、大菊混入排行榜
FLOWER_KEYWORDS = ["菊", "玫瑰", "百合", "蘭花", "向日葵", "滿天星", "康乃馨",
                   "鬱金香", "洋桔梗", "火鶴", "文心蘭", "繡球", "海芋", "劍蘭",
                   # 2026-12-15 使用者清單發現的花材/觀葉
                   "石蒜", "臘梅", "花材", "虎頭蘭", "針墊花", "風鈴花", "羊齒",
                   "金翠花", "金鎚花", "金魚草", "蔓綠絨", "陸蓮花", "雞冠花",
                   "雪松", "雲龍柳", "電信蘭", "香冠柏", "鶴焦", "鶴蕉", "麒麟草",
                   "黃梔花", "椰心葉", "黃金側柏", "黑種草", "龍文蘭",
                   "OT",
                   "OT大連",
                   "OT帕雷諾",
                   "OT康卡多",
                   "OT曼尼薩",
                   "OT瑪丹娜",
                   "OT競爭者",
                   "OT紅福特",
                   "OT試金石",
                   "仙丹花",
                   "伯利恆之星",
                   "八角金盤",
                   "其他花類",
                   "其它花卉",
                   "切葉類",
                   "初雪草",
                   "千代蘭",
                   "千日紅",
                   "卡斯比亞",
                   "唐棉",
                   "嘉德麗蘭",
                   "垂雞冠",
                   "壽松",
                   "夕霧草",
                   "夜來香",
                   "夢幻草",
                   "大理花",
                   "大飛燕草",
                   "天堂鳥",
                   "孔雀",
                   "孔雀混色",
                   "孤挺花",
                   "小天堂鳥",
                   "小飛燕草",
                   "尤加利葉",
                   "山蘇葉",
                   "扁柏",
                   "拖鞋蘭",
                   "新文竹",
                   "星辰花",
                   "星點木",
                   "春樹蘭",
                   "松蟲草",
                   "柔麗絲",
                   "槍型雞冠花",
                   "樹蘭",
                   "水晶花",
                   "水晶香水",
                   "水燭葉",
                   "洋吉梗",
                   "深山櫻",
                   "火焰雞冠花",
                   "珊瑚鳳梨",
                   "白孔雀",
                   "白日草",
                   "白竹",
                   "白頭翁",
                   "睡蓮",
                   "石斛蘭",
                   "石蓮花",
                   "秀線",
                   "粉孔雀",
                   "紅竹",
                   "紅薑花",
                   "紐西蘭麻",
                   "紫孔雀",
                   "紫羅蘭",
                   "綠春蘭葉",
                   "美女撫子",
                   "翠珠花",
                   "腎藥蘭",
                   "花竹",
                   "茉莉花",
                   "茶花",
                   "萬代蘭",
                   "葉牡丹",
                   "葉蘭",
                   "蓮花竹",
                   "薊花(紅花)",
                   "藍星花",
                   "虎斑木葉",
                   "虎頭蘭",
                   "蜘蛛蘭",
                   "蝴蝶蘭",
                   "補血草",
                   "觀花鳳梨花",
                   "觀賞辣椒",
                   "變色葉",
                   "貓柳",
                   "貝殼花",
                   "進口丹頂(蔥花)",
                   "進口其它花卉",
                   "進口切葉類",
                   "進口嘉蘭",
                   "進口大飛燕草",
                   "進口孤挺花",
                   "進口小蒼蘭",
                   "進口小飛燕草",
                   "進口尤加利葉",
                   "進口帝王花",
                   "進口星辰花",
                   "進口棉花",
                   "進口樺木(假葉)",
                   "進口水仙花",
                   "進口水晶花",
                   "進口泡盛草",
                   "進口牡丹花",
                   "進口百子蓮(愛情)",
                   "進口石斛蘭",
                   "進口石蒜",
                   "進口臘梅",
                   "進口花材",
                   "進口虎頭蘭",
                   "進口針墊花",
                   "進口風鈴花",
                   "進口高山羊齒",
                   "金翠花",
                   "金鎚花",
                   "金魚草",
                   "鋸齒蔓綠絨葉",
                   "陸蓮花",
                   "雞冠花",
                   "雪松",
                   "雲龍柳",
                   "電信蘭葉",
                   "青竹",
                   "風鈴花",
                   "香冠柏",
                   "高山羊齒",
                   "鶴焦",
                   "鶴蕉紅美人",
                   "麒麟草",
                   "黃梔花",
                   "黃椰心葉",
                   "黃金側柏",
                   "黑種草",
                   "龍文蘭"]
MIN_RECENT_VOLUME_KG = 20000
MEAT_FISH_KEYWORDS = ["魚","鯛","鱸","鯧","魠","透抽","魷魚","蝦","蟹","蛤","牡蠣","毛豬","白肉雞","雞蛋"]
MIN_MEAT_FISH_VOLUME_KG = 500
MIN_BASELINE_DAYS = 20
MAX_PLAUSIBLE_PRICE = 1000.0


def load_daily(conn: sqlite3.Connection) -> dict:
    """回傳 {品名: {日期: (加權均價, 總交易量)}} 與異常列數。"""
    rows = conn.execute("""
        SELECT trade_date, crop_name, price_avg, volume_kg
        FROM wholesale_prices
        WHERE is_closed = 0 AND price_avg > 0 AND volume_kg > 0
    """).fetchall()
    agg = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0]))
    anomalies = 0
    for trade_date, crop, price, volume in rows:
        crop = EXTRA_ALIASES.get(crop, crop)
        if crop in EXCLUDE_CROPS or any(k in crop for k in FLOWER_KEYWORDS):
            continue
        if price > MAX_PLAUSIBLE_PRICE:
            anomalies += 1
            continue
        cell = agg[crop][trade_date]
        cell[0] += price * volume
        cell[1] += volume
    daily = {
        crop: {d: (pv / vol, vol) for d, (pv, vol) in days.items() if vol > 0}
        for crop, days in agg.items()
    }
    return daily, anomalies


def weighted_avg(days: dict, start: date, end: date):
    pv = vol = 0.0
    n_days = 0
    for d_str, (price, volume) in days.items():
        d = date.fromisoformat(d_str)
        if start <= d <= end:
            pv += price * volume
            vol += volume
            n_days += 1
    return (pv / vol if vol else None), vol, n_days


def compute_rankings(daily: dict, as_of: date) -> list:
    recent_start = as_of - timedelta(days=6)
    prev_end = recent_start - timedelta(days=1)
    prev_start = prev_end - timedelta(days=6)
    base_end = prev_end
    base_start = base_end - timedelta(days=89)
    results = []
    for crop, days in daily.items():
        recent_price, recent_vol, recent_days = weighted_avg(days, recent_start, as_of)
        min_vol = MIN_MEAT_FISH_VOLUME_KG if any(k in crop for k in MEAT_FISH_KEYWORDS) else MIN_RECENT_VOLUME_KG
        if recent_price is None or recent_vol < min_vol:
            continue
        baseline_prices = [p for d_str, (p, _v) in days.items()
                           if base_start <= date.fromisoformat(d_str) <= base_end]
        if len(baseline_prices) < MIN_BASELINE_DAYS:
            continue
        baseline_median = statistics.median(baseline_prices)
        prev_price, _pv, _pd = weighted_avg(days, prev_start, prev_end)
        results.append({
            "crop": crop,
            "recent_price": round(recent_price, 1),
            "baseline_median": round(baseline_median, 1),
            "cheap_index": round(recent_price / baseline_median, 3),
            "wow_change_pct": (round((recent_price / prev_price - 1) * 100, 1)
                               if prev_price else None),
            "recent_volume_kg": int(recent_vol),
            "recent_days": recent_days,
            "baseline_days": len(baseline_prices),
        })
    return sorted(results, key=lambda r: r["cheap_index"])


def render(rankings: list, as_of: date, anomalies: int, top: int) -> str:
    cheap = rankings[:top]
    # 警示榜只列真正偏貴者（指數 >= 1.15），避免把正常價格包裝成警示
    hikes = [r for r in sorted(rankings, key=lambda r: -r["cheap_index"])
             if r["cheap_index"] >= 1.15][:top]
    lines = [
        f"# 本週菜籃雷達（資料至 {as_of}，批發價）",
        f"入榜品項 {len(rankings)} 種；異常價排除 {anomalies} 列。"
        "便宜指數 = 近7日均價 ÷ 基準期中位數，<0.8 相對便宜、>1.3 明顯漲價。",
        "",
        "## 本週便宜榜",
        "| 品項 | 近7日均價(元/公斤) | 基準中位數 | 便宜指數 | 週漲跌 | 近7日交易量(公斤) |",
        "|---|---|---|---|---|---|",
    ]
    for r in cheap:
        wow = f"{r['wow_change_pct']:+.1f}%" if r["wow_change_pct"] is not None else "—"
        lines.append(f"| {r['crop']} | {r['recent_price']} | {r['baseline_median']} "
                     f"| {r['cheap_index']} | {wow} | {r['recent_volume_kg']:,} |")
    lines += ["", "## 漲價警示榜",
              "| 品項 | 近7日均價(元/公斤) | 基準中位數 | 便宜指數 | 週漲跌 | 近7日交易量(公斤) |",
              "|---|---|---|---|---|---|"]
    for r in hikes:
        wow = f"{r['wow_change_pct']:+.1f}%" if r["wow_change_pct"] is not None else "—"
        lines.append(f"| {r['crop']} | {r['recent_price']} | {r['baseline_median']} "
                     f"| {r['cheap_index']} | {wow} | {r['recent_volume_kg']:,} |")
    return "\n".join(lines)


def self_test() -> int:
    conn = sqlite3.connect(":memory:")
    conn.execute("""CREATE TABLE wholesale_prices (
        trade_date TEXT, crop_code TEXT, crop_name_raw TEXT, crop_name TEXT,
        market_code TEXT, market_name TEXT, price_high REAL, price_mid REAL,
        price_low REAL, price_avg REAL, volume_kg REAL, is_closed INTEGER)""")
    as_of = date(2026, 12, 15)
    rows = []
    for i in range(97):  # 90 天基準 + 近 7 日
        d = (as_of - timedelta(days=96 - i)).isoformat()
        cheap_price = 10.0 if i >= 90 else 20.0   # 近7日腰斬 -> 指數 0.5
        hike_price = 40.0 if i >= 90 else 20.0    # 近7日翻倍 -> 指數 2.0
        rows.append((d, "A", "便宜菜", "便宜菜", "109", "台北一", 0, 0, 0, cheap_price, 10000, 0))
        rows.append((d, "B", "漲價菜", "漲價菜", "109", "台北一", 0, 0, 0, hike_price, 10000, 0))
        rows.append((d, "C", "其他", "其他", "109", "台北一", 0, 0, 0, 5.0, 99999, 0))
    conn.executemany("INSERT INTO wholesale_prices VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    daily, anomalies = load_daily(conn)
    rankings = compute_rankings(daily, as_of)
    assert rankings[0]["crop"] == "便宜菜" and rankings[0]["cheap_index"] == 0.5, rankings
    assert rankings[-1]["crop"] == "漲價菜" and rankings[-1]["cheap_index"] == 2.0, rankings
    assert all(r["crop"] != "其他" for r in rankings)
    print("self-test OK：加權均價、便宜指數、篩選原則皆通過")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="便宜指數與漲跌警示計算")
    ap.add_argument("--top", type=int, default=15, help="每榜顯示名數")
    ap.add_argument("--db", type=Path, default=DB_PATH, help="SQLite 路徑")
    ap.add_argument("--self-test", action="store_true", help="合成資料自我測試")
    args = ap.parse_args()
    if args.self_test:
        sys.exit(self_test())
    if not args.db.exists():
        print(f"找不到資料庫 {args.db}，請先跑 fetch_archive.py --backfill 90", file=sys.stderr)
        sys.exit(2)
    conn = sqlite3.connect(args.db)
    max_date = conn.execute("SELECT MAX(trade_date) FROM wholesale_prices").fetchone()[0]
    as_of = date.fromisoformat(max_date)
    daily, anomalies = load_daily(conn)
    rankings = compute_rankings(daily, as_of)
    print(render(rankings, as_of, anomalies, args.top))
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(
        {"as_of": max_date, "anomalies_excluded": anomalies, "rankings": rankings},
        ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n完整排名已寫入 {OUT_JSON}")
