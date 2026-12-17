#!/usr/bin/env python3
"""
本週菜籃雷達 — 農產品交易行情抓取與每日存檔

資料來源：農業部農業資料開放平臺「農產品交易行情」(id=037)
  https://data.moa.gov.tw/Service/OpenData/FromM/FarmTransData.aspx
  免金鑰、政府資料開放授權條款第 1 版；官方每日更新排程約 6/8/10/11/12/22 時。
  歷史查詢：StartDate / EndDate 用民國年格式 (115.12.15)，以 $top/$skip 分頁。

用法：
  python3 fetch_archive.py --validate          # 資料驗證：近7日 + 90天前單日歷史查詢
  python3 fetch_archive.py --daily             # 每日存檔：抓近4日、寫入 SQLite（冪等，可重跑）
  python3 fetch_archive.py --backfill 90       # 回補過去 90 天歷史（逐週分段抓取）
  python3 fetch_archive.py --self-test         # 離線自我測試，不連網

排程建議（本機或台灣網路環境 cron，每日 13:00 與 23:00 各跑一次 --daily）：
  0 13,23 * * * cd /path/to/basket-radar && python3 fetch_archive.py --daily >> archive.log 2>&1

注意：data.moa.gov.tw 對部分海外/機房 IP 可能連線逾時；若抓取失敗，
先換台灣網路環境重試，不要判定資料集下架。批發價非零售價，呈現時須標示。
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import sqlite3
import sys
import time
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

try:
    import requests
except ImportError:
    requests = None

ENDPOINT = "https://data.moa.gov.tw/Service/OpenData/FromM/FarmTransData.aspx"
USER_AGENT = "BasketRadar/1.0 (personal portfolio; MOA open data; daily archive)"
PAGE_SIZE = 10000
REQUEST_INTERVAL_SEC = 1.0
DB_PATH = Path(__file__).parent / "data" / "basket_radar.db"
RAW_DIR = Path(__file__).parent / "data" / "raw"

# 消費者品名別名（起始對照，依實際交易量逐步擴充）
ALIASES = {
    "甘藍": "高麗菜",
    "包心白菜": "大白菜",
    "青江白菜": "青江菜",
    "蕹菜": "空心菜",
    "萵苣菜": "萵苣",
    "胡瓜": "小黃瓜",
    "花胡瓜": "小黃瓜",
    "南瓜": "南瓜",
    "甘薯": "地瓜",
    "馬鈴薯": "馬鈴薯",
    "洋蔥": "洋蔥",
    "番茄": "番茄",
    "茄子": "茄子",
    "青椒": "青椒",
    "甜椒": "甜椒",
    "絲瓜": "絲瓜",
    "苦瓜": "苦瓜",
    "冬瓜": "冬瓜",
    "蘿蔔": "白蘿蔔",
    "胡蘿蔔": "紅蘿蔔",
    "菠菜": "菠菜",
    "芹菜": "芹菜",
    "韭菜": "韭菜",
    "蔥": "青蔥",
    "蒜頭": "蒜頭",
    "薑": "老薑",
    "香蕉": "香蕉",
    "鳳梨": "鳳梨",
    "木瓜": "木瓜",
    "西瓜": "西瓜",
    "芒果": "芒果",
    "葡萄": "葡萄",
    "蘋果": "蘋果",
    "梨": "水梨",
    "柑橘": "柑橘",
    "檸檬": "檸檬",
    "草莓": "草莓",
    "番石榴": "芭樂",
    "蓮霧": "蓮霧",
    "釋迦": "釋迦",
    "火龍果": "火龍果",
    "百香果": "百香果",
}


def roc(d: date) -> str:
    """西元日期轉民國年格式 115.12.15。"""
    return f"{d.year - 1911}.{d.month:02d}.{d.day:02d}"


def parse_roc(s: str) -> date:
    y, m, dd = s.strip().split(".")
    return date(int(y) + 1911, int(m), int(dd))


def base_crop_name(name: str) -> str:
    """作物名稱去品種後綴並套別名：甘藍-初秋 -> 高麗菜。"""
    base = name.split("-")[0].strip()
    return ALIASES.get(base, base)


class MoaClient:
    def __init__(self):
        if requests is None:
            raise SystemExit("需要 requests：pip install requests pandas")
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT})
        self._last = 0.0

    def _get_csv(self, params: dict) -> list:
        wait = REQUEST_INTERVAL_SEC - (time.time() - self._last)
        if wait > 0:
            time.sleep(wait)
        resp = self.session.get(ENDPOINT, params=params, timeout=40)
        self._last = time.time()
        resp.raise_for_status()
        text = resp.content.decode("utf-8-sig")
        return list(csv.DictReader(io.StringIO(text)))

    def fetch_range(self, start: date, end: date) -> list:
        """抓日期區間全部市場/品項，自動分頁。"""
        rows, skip = [], 0
        for _ in range(10):  # 上限保護：CSV 端點可能忽略分頁參數，避免無限迴圈
            page = self._get_csv({
                "FOTT": "CSV", "IsTransData": "1", "UnitId": "037",
                "StartDate": roc(start), "EndDate": roc(end),
                "$top": PAGE_SIZE, "$skip": skip,
            })
            rows.extend(page)
            if len(page) < PAGE_SIZE:
                return rows
            skip += PAGE_SIZE

    def probe_raw(self, params: dict) -> tuple:
        """原始回應探測：回傳 (status, content_type, bytes, 前300字)。"""
        wait = REQUEST_INTERVAL_SEC - (time.time() - self._last)
        if wait > 0:
            time.sleep(wait)
        resp = self.session.get(ENDPOINT, params=params, timeout=40)
        self._last = time.time()
        text = resp.content.decode("utf-8-sig", errors="replace")
        return resp.status_code, resp.headers.get("Content-Type", ""), len(resp.content), text[:300]


def _field(row: dict, *names: str) -> str:
    """依序取第一個存在的欄位（CSV 實際欄名為平均價/交易量，網頁版帶單位後綴）。"""
    for n in names:
        if row.get(n) not in (None, ""):
            return row[n]
    return "0"


def normalize(rows: list) -> list:
    """欄位正規化：日期轉西元、數值轉 float、標記休市、品名歸一。"""
    out = []
    for r in rows:
        try:
            trade_date = parse_roc(r["交易日期"]).isoformat()
            avg = float(_field(r, "平均價", "平均價(元_公斤)"))
            volume = float(_field(r, "交易量", "交易量(公斤)"))
        except (KeyError, ValueError):
            continue
        name = (r.get("作物名稱") or "").strip()
        out.append({
            "trade_date": trade_date,
            "crop_code": (r.get("作物代號") or "").strip(),
            "crop_name_raw": name,
            "crop_name": base_crop_name(name),
            "market_code": (r.get("市場代號") or "").strip(),
            "market_name": (r.get("市場名稱") or "").strip(),
            "price_high": float(_field(r, "上價", "上價(元_公斤)")),
            "price_mid": float(_field(r, "中價", "中價(元_公斤)")),
            "price_low": float(_field(r, "下價", "下價(元_公斤)")),
            "price_avg": avg,
            "volume_kg": volume,
            "is_closed": 1 if name == "休市" or avg == 0 else 0,
        })
    return out


def init_db(path: Path = DB_PATH) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS wholesale_prices (
            trade_date TEXT, crop_code TEXT, crop_name_raw TEXT, crop_name TEXT,
            market_code TEXT, market_name TEXT,
            price_high REAL, price_mid REAL, price_low REAL, price_avg REAL,
            volume_kg REAL, is_closed INTEGER,
            PRIMARY KEY (trade_date, crop_code, crop_name_raw, market_code)
        )""")
    conn.commit()
    return conn


def upsert(conn: sqlite3.Connection, records: list) -> int:
    conn.executemany("""
        INSERT OR REPLACE INTO wholesale_prices VALUES
        (:trade_date,:crop_code,:crop_name_raw,:crop_name,:market_code,:market_name,
         :price_high,:price_mid,:price_low,:price_avg,:volume_kg,:is_closed)
    """, records)
    conn.commit()
    return len(records)


def summarize(records: list, label: str) -> dict:
    valid = [r for r in records if not r["is_closed"]]
    dates = sorted({r["trade_date"] for r in records})
    summary = {
        "label": label,
        "rows_total": len(records),
        "rows_valid": len(valid),
        "rows_closed": len(records) - len(valid),
        "trade_dates": dates,
        "markets": len({r["market_name"] for r in valid}),
        "crops_raw": len({r["crop_name_raw"] for r in valid}),
        "crops_normalized": len({r["crop_name"] for r in valid}),
        "top_volume_crops": Counter(
            {c: sum(r["volume_kg"] for r in valid if r["crop_name"] == c)
             for c in {r["crop_name"] for r in valid}}
        ).most_common(10),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return summary


def cmd_validate(client: MoaClient) -> int:
    today = date.today()
    print(f"== 近 7 日查詢（{today - timedelta(days=6)} ~ {today}）==")
    recent = normalize(client.fetch_range(today - timedelta(days=6), today))
    summarize(recent, "recent_7d")
    probe = today - timedelta(days=90)
    print(f"== 歷史查詢測試（90 天前單日 {probe}）==")
    hist = normalize(client.fetch_range(probe, probe))
    summarize(hist, "history_90d_ago")
    print("驗證結論：歷史查詢" + ("可用，可回補 90 天基準" if hist
          else "回傳 0 筆，可能是參數組合問題，請跑 --probe 探測正確參數"))
    return 0


def cmd_probe(client: MoaClient) -> int:
    """逐一測試參數組合，找出回傳資料的那組。"""
    today = date.today()
    recent_start, recent_end = roc(today - timedelta(days=3)), roc(today)
    hist_day = roc(today - timedelta(days=90))
    variants = [
        ("A 近期預設下載（無日期）",
         {"FOTT": "CSV", "IsTransData": "1", "UnitId": "037"}),
        ("B CSV+日期（無其他參數）",
         {"FOTT": "CSV", "StartDate": recent_start, "EndDate": recent_end}),
        ("C CSV+日期+top/skip（無$）",
         {"FOTT": "CSV", "StartDate": recent_start, "EndDate": recent_end,
          "top": 9999, "skip": 0}),
        ("D JSON+$top/$skip+日期",
         {"$top": 9999, "$skip": 0, "StartDate": recent_start, "EndDate": recent_end}),
        ("E CSV+歷史單日",
         {"FOTT": "CSV", "StartDate": hist_day, "EndDate": hist_day}),
        ("F 目前腳本組合（對照組）",
         {"FOTT": "CSV", "IsTransData": "1", "UnitId": "037",
          "StartDate": recent_start, "EndDate": recent_end,
          "$top": PAGE_SIZE, "$skip": 0}),
    ]
    for label, params in variants:
        try:
            status, ctype, size, head = client.probe_raw(params)
            lines = head.count("\n")
            print(f"\n[{label}] status={status} type={ctype} bytes={size}")
            print(head.replace("\n", " | ")[:300])
        except Exception as e:
            print(f"\n[{label}] 失敗：{e.__class__.__name__}: {e}")
    print("\n請把以上全部輸出貼回來，依 bytes 大小與內容判斷哪組參數可用。")
    return 0


def cmd_daily(client: MoaClient) -> int:
    today = date.today()
    records = normalize(client.fetch_range(today - timedelta(days=3), today))
    conn = init_db()
    n = upsert(conn, records)
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    print(f"[{today}] 存檔完成：{n} 筆寫入 {DB_PATH}")
    summarize(records, "daily")
    return 0


def cmd_backfill(client: MoaClient, days: int) -> int:
    today = date.today()
    conn = init_db()
    total = 0
    start = today - timedelta(days=days)
    while start <= today:
        end = min(start + timedelta(days=6), today)
        records = normalize(client.fetch_range(start, end))
        total += upsert(conn, records)
        print(f"回補 {start} ~ {end}：{len(records)} 筆（累計 {total}）")
        start = end + timedelta(days=1)
    return 0


FIXTURE = [
    # 2026-12-15 本機 probe 實測的 CSV 實際欄名（無單位後綴）
    {"交易日期": "115.12.15", "種類代碼": "N04", "作物代號": "LA1", "作物名稱": "甘藍-初秋",
     "市場代號": "109", "市場名稱": "台北一", "上價": "25.0",
     "中價": "20.0", "下價": "15.0", "平均價": "19.5", "交易量": "50000"},
    {"交易日期": "115.12.15", "種類代碼": "N04", "作物代號": "rest", "作物名稱": "休市",
     "市場代號": "104", "市場名稱": "台北二", "上價": "0",
     "中價": "0", "下價": "0", "平均價": "0", "交易量": "0"},
]


def self_test() -> int:
    assert roc(date(2026, 12, 15)) == "115.12.15"
    assert parse_roc("115.12.15") == date(2026, 12, 15)
    assert base_crop_name("甘藍-初秋") == "高麗菜"
    assert base_crop_name("蕹菜-水蕹菜") == "空心菜"
    records = normalize(FIXTURE)
    assert records[0]["crop_name"] == "高麗菜" and records[0]["is_closed"] == 0
    assert records[1]["is_closed"] == 1
    conn = init_db(Path("/tmp/basket_radar_selftest.db"))
    assert upsert(conn, records) == 2
    assert upsert(conn, records) == 2  # 冪等重跑
    count = conn.execute("SELECT COUNT(*) FROM wholesale_prices").fetchone()[0]
    assert count == 2, count
    print("self-test OK：民國年轉換、別名歸一、休市標記、SQLite 冪等存檔皆通過")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="本週菜籃雷達資料抓取與存檔")
    ap.add_argument("--validate", action="store_true", help="資料驗證（近7日+歷史查詢）")
    ap.add_argument("--probe", action="store_true", help="參數組合探測（回傳0筆時用）")
    ap.add_argument("--daily", action="store_true", help="每日存檔（近4日寫入 SQLite）")
    ap.add_argument("--backfill", type=int, metavar="DAYS", help="回補過去 N 天歷史")
    ap.add_argument("--self-test", action="store_true", help="離線自我測試")
    args = ap.parse_args()
    if args.self_test:
        sys.exit(self_test())
    client = MoaClient()
    try:
        if args.probe:
            sys.exit(cmd_probe(client))
        if args.validate:
            sys.exit(cmd_validate(client))
        if args.daily:
            sys.exit(cmd_daily(client))
        if args.backfill:
            sys.exit(cmd_backfill(client, args.backfill))
    except requests.exceptions.RequestException as e:
        print(f"抓取失敗：{e.__class__.__name__}。data.moa.gov.tw 對部分海外/機房 IP "
              "會拒絕連線，請改在台灣網路環境（本機）重跑；這不代表資料集下架。",
              file=sys.stderr)
        sys.exit(2)
    ap.print_help()
