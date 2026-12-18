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
  python3 fetch_archive.py --backfill 90       # 回補過去 90 天歷史（蔬果逐週、肉魚只抓一次）
  python3 fetch_archive.py --backfill-meat-fish 90  # 只回補肉魚蛋（蔬果已回補時用這個，快很多）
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
    "包心白": "大白菜",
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



# ---------- 肉類/魚類 ----------
FISH_WHITELIST = ["午仔魚","黑鯛","金目鱸","肉魚","黃花","白帶魚","吳郭魚","虱目魚","虱目魚肚",
 "黑鯧","白鯧","白北","土魠","加州鱸","狗母","透抽","魷魚","蝦","蟹","蛤","牡蠣","鮭魚","鯖魚",
 "秋刀魚","鰻魚","石斑","龍膽","紅目鰱","剝皮魚","金線魚","馬頭魚","旗魚","鮪魚","鯊魚","海鱺","烏魚","虱目"]
BASE_URL = "https://data.moa.gov.tw/Service/OpenData/FromM/"

def parse_roc_compact(s: str) -> date:
    s = s.strip()
    return date(int(s[:3]) + 1911, int(s[3:5]), int(s[5:7]))

def _rec(trade_date, code, raw, name, market, avg, volume, high=0, mid=0, low=0):
    return {"trade_date": trade_date, "crop_code": code, "crop_name_raw": raw,
            "crop_name": name, "market_code": market, "market_name": market,
            "price_high": high, "price_mid": mid, "price_low": low,
            "price_avg": avg, "volume_kg": volume, "is_closed": 1 if avg == 0 else 0}

def roc_compact(d: date) -> str:
    """西元日期轉民國緊湊格式 1151218（魚類端點只吃這種，帶點格式會回空）。"""
    return f"{d.year - 1911}{d.month:02d}{d.day:02d}"


def _get_csv_page(session, url, params, label):
    """抓一頁 CSV，逾時/連線錯誤自動重試 2 次；每步都印出來，不會看起來沒反應。"""
    last_err = None
    for attempt in range(3):
        try:
            r = session.get(url, params=params, timeout=60)
            r.raise_for_status()
            return list(csv.DictReader(io.StringIO(r.content.decode("utf-8-sig"))))
        except Exception as e:  # requests 例外型別不一，統一重試
            last_err = e
            print(f"  {label} 第 {attempt + 1} 次失敗（{type(e).__name__}），重試中…", flush=True)
            time.sleep(2)
    raise last_err


def _fetch_pages(session, url, base_params, start, label):
    """分頁抓取直到涵蓋 start 為止。

    2026-12-18 實測：農業部單頁上限 9999 筆，$top/$skip 分頁有效，
    資料由新到舊排列。所以只要某頁最舊日期已早於 start 就停，
    不需要（也不能）無條件抓滿 20 頁——舊版就是這樣慢到像沒反應。
    """
    rows, skip = [], 0
    for page_no in range(1, 21):
        page = _get_csv_page(session, url,
                             {**base_params, "$top": 9999, "$skip": skip}, label)
        rows.extend(page)
        dates = []
        for r in page:
            try:
                dates.append(parse_roc_compact(r["交易日期"]))
            except (KeyError, ValueError, IndexError):
                pass
        span = f"{min(dates)} ~ {max(dates)}" if dates else "無日期"
        print(f"  {label} 第 {page_no} 頁：{len(page)} 筆（{span}）", flush=True)
        if len(page) < 9999 or (dates and min(dates) < start):
            break
        skip += 9999
    return rows


def fetch_fish(session, start, end):
    # 魚類端點日期要用緊湊格式 1151215；帶點格式 115.12.15 會回空（2026-12-18 實測）
    rows = _fetch_pages(session, BASE_URL + "AquaticTransData.aspx", {
        "FOTT": "CSV", "IsTransData": "1",
        "StartDate": roc_compact(start), "EndDate": roc_compact(end)}, start, "魚類")
    out = []
    for r in rows:
        name = (r.get("魚貨名稱") or "").strip()
        if not any(w in name for w in FISH_WHITELIST): continue
        try:
            d = parse_roc_compact(r["交易日期"])
            if not (start <= d <= end): continue
            out.append(_rec(d.isoformat(),
                "FISH" + (r.get("品種代碼") or ""), name, name,
                (r.get("市場名稱") or "").strip(), float(r.get("平均價") or 0),
                float(r.get("交易量") or 0), float(r.get("上價") or 0),
                float(r.get("中價") or 0), float(r.get("下價") or 0)))
        except (KeyError, ValueError):
            continue
    return out

def fetch_hog(session, start, end):
    # 毛豬端點忽略 StartDate/EndDate（2026-12-18 實測：帶不帶都回同樣 9999 筆），
    # 第一頁就涵蓋近 22 個月，所以分頁到涵蓋 start 就停，通常一頁搞定，再於程式內篩日期。
    rows = _fetch_pages(session, BASE_URL + "AnimalTransData.aspx", {
        "FOTT": "CSV", "IsTransData": "1", "UnitId": "026"}, start, "毛豬")
    out = []
    for row in rows:
        try:
            heads = float(row.get("成交頭數-總數") or 0)
            weight = float(row.get("成交頭數-平均重量") or 0)
            d = parse_roc_compact(row["交易日期"])
            if not (start <= d <= end): continue
            out.append(_rec(d.isoformat(),
                "HOG", "毛豬", "毛豬（活體）", (row.get("市場名稱") or "").strip(),
                float(row.get("成交頭數-平均價格") or 0), heads * weight))
        except (KeyError, ValueError):
            continue
    return out

def fetch_poultry(session, start=None, end=None):
    """家禽寬表 JSON：白肉雞/雞蛋產地價（元/台斤 -> 元/公斤 x1.6667）。"""
    r = session.get(BASE_URL + "PoultryTransData.aspx", timeout=60)
    r.raise_for_status()
    data = r.json()
    rows = data if isinstance(data, list) else next(v for v in data.values() if isinstance(v, list))
    out = []
    for row in rows:
        try:
            d = row["日期"].replace("/", "-")
            if start and end and not (start.isoformat() <= d <= end.isoformat()):
                continue
            for col, name in [("白肉雞(2.0Kg以上)", "白肉雞（產地）"), ("雞蛋(產地)", "雞蛋（產地）")]:
                price = float(row.get(col) or 0)
                if price:
                    out.append(_rec(d, "POULTRY", col, name, "產地", round(price * 1.6667, 1), 100000))
        except (KeyError, ValueError):
            continue
    return out


def _fetch_wide(session, endpoint, unit_id, col_map, start, end):
    """家禽寬表通用抓取：col_map = [(欄位, 品名)]，元/台斤 -> 元/公斤。"""
    r = session.get(BASE_URL + endpoint, params={"IsTransData": "1", "UnitId": unit_id}, timeout=60)
    r.raise_for_status()
    data = r.json()
    rows = data if isinstance(data, list) else next(v for v in data.values() if isinstance(v, list))
    out = []
    for row in rows:
        try:
            d = row["日期"].replace("/", "-")
            if start and end and not (start.isoformat() <= d <= end.isoformat()):
                continue
            for col, name in col_map:
                try:
                    price = float(row.get(col) or 0)
                except ValueError:
                    continue  # 休市等文字
                if price:
                    out.append(_rec(d, "POULTRY", col, name, "產地", round(price * 1.6667, 1), 100000))
        except (KeyError, ValueError):
            continue
    return out

def fetch_goose_duck(session, start=None, end=None):
    return _fetch_wide(session, "PoultryTransGooseDuckData.aspx", "058",
        [("肉鵝(白羅曼)", "肉鵝（產地）"), ("正番鴨(公)", "番鴨（產地）"),
         ("土番鴨(75天)", "土番鴨（產地）"), ("鴨蛋(新蛋)(台南)", "鴨蛋（產地）")], start, end)

def fetch_native_chicken(session, start=None, end=None):
    return _fetch_wide(session, "PoultryTransLocalRedChickenData.aspx", "080",
        [("紅羽土雞北區(公)", "紅羽土雞（產地）")], start, end)

def fetch_meat_fish(session, start, end):
    records = []
    for label, fn in [("魚類", lambda: fetch_fish(session, start, end)),
                      ("毛豬", lambda: fetch_hog(session, start, end)),
                      ("家禽", lambda: fetch_poultry(session, start, end)),
                      ("鴨鵝", lambda: fetch_goose_duck(session, start, end)),
                      ("土雞", lambda: fetch_native_chicken(session, start, end))]:
        print(f"{label}抓取中（{start} ~ {end}）…", flush=True)
        try:
            got = fn(); records.extend(got); print(f"{label}: {len(got)} 筆", flush=True)
        except Exception as e:
            print(f"{label} 抓取失敗（略過）: {e}", flush=True)
    return records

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
    records += fetch_meat_fish(client.session, today - timedelta(days=3), today)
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
    range_start = today - timedelta(days=days)
    start = range_start
    while start <= today:
        end = min(start + timedelta(days=6), today)
        print(f"蔬果回補 {start} ~ {end} 抓取中…", flush=True)
        records = normalize(client.fetch_range(start, end))
        total += upsert(conn, records)
        print(f"回補 {start} ~ {end}：{len(records)} 筆（累計 {total}）", flush=True)
        start = end + timedelta(days=1)
    # 肉魚蛋整個區間只抓一次（舊版每週重抓全量，慢到像沒反應）
    records = fetch_meat_fish(client.session, range_start, today)
    total += upsert(conn, records)
    print(f"肉魚蛋回補 {range_start} ~ {today}：{len(records)} 筆（累計 {total}）", flush=True)
    return 0


def cmd_backfill_meat_fish(client: MoaClient, days: int) -> int:
    """只回補肉魚蛋。蔬果 90 天已在 DB 時用這個，不必重跑蔬果回補。"""
    today = date.today()
    start = today - timedelta(days=days)
    records = fetch_meat_fish(client.session, start, today)
    conn = init_db()
    n = upsert(conn, records)
    print(f"肉魚蛋回補完成：{n} 筆寫入 {DB_PATH}（{start} ~ {today}）", flush=True)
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
    assert roc_compact(date(2026, 12, 18)) == "1151218"
    assert parse_roc_compact("1151218") == date(2026, 12, 18)

    class FakeResp:
        def __init__(self, text): self.content = text.encode("utf-8")
        def raise_for_status(self): pass

    class FakeSession:
        """模擬農業部分頁：每頁 9999 筆、日期由新到舊，記錄被抓了幾頁。"""
        def __init__(self): self.calls = 0
        def get(self, url, params=None, timeout=None):
            self.calls += 1
            skip = params["$skip"]
            lines = ["交易日期,品種代碼,魚貨名稱,市場名稱,上價,中價,下價,交易量,平均價"]
            for i in range(9999):
                d = date(2026, 12, 18) - timedelta(days=(skip + i) // 600)
                lines.append(f"{roc_compact(d)},1011,吳郭魚,斗南,64.3,45.0,36.8,100,47.2")
            return FakeResp("\n".join(lines))

    fake = FakeSession()
    fish = fetch_fish(fake, date(2026, 12, 18) - timedelta(days=90), date(2026, 12, 18))
    # 90 天約需 6 頁（9999 筆≈16 天）；舊版無條件抓 20 頁，這裡必須明顯少於 20
    assert fake.calls <= 7, fake.calls
    assert fish and all("2026-09-19" <= r["trade_date"] <= "2026-12-18" for r in fish)
    print("self-test OK：民國年轉換、別名歸一、休市標記、SQLite 冪等存檔、"
          f"魚類分頁只抓 {fake.calls} 頁即涵蓋 90 天，皆通過")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="本週菜籃雷達資料抓取與存檔")
    ap.add_argument("--validate", action="store_true", help="資料驗證（近7日+歷史查詢）")
    ap.add_argument("--probe", action="store_true", help="參數組合探測（回傳0筆時用）")
    ap.add_argument("--daily", action="store_true", help="每日存檔（近4日寫入 SQLite）")
    ap.add_argument("--backfill", type=int, metavar="DAYS", help="回補過去 N 天歷史")
    ap.add_argument("--backfill-meat-fish", type=int, metavar="DAYS",
                    help="只回補過去 N 天肉魚蛋（蔬果已回補時用）")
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
        if args.backfill_meat_fish:
            sys.exit(cmd_backfill_meat_fish(client, args.backfill_meat_fish))
    except requests.exceptions.RequestException as e:
        print(f"抓取失敗：{e.__class__.__name__}。data.moa.gov.tw 對部分海外/機房 IP "
              "會拒絕連線，請改在台灣網路環境（本機）重跑；這不代表資料集下架。",
              file=sys.stderr)
        sys.exit(2)
    ap.print_help()
