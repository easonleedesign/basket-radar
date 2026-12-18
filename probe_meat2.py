#!/usr/bin/env python3
"""探測 v2：家禽 JSON 解析、毛豬找正確端點。"""
import json, sys
from collections import Counter
try:
    import requests
except ImportError:
    sys.exit("請先 pip install requests")
BASE="https://data.moa.gov.tw/Service/OpenData/FromM/"
# 家禽：上次回 JSON，直接解析
try:
    r=requests.get(BASE+"PoultryTransData.aspx", timeout=30)
    print(f"=== 家禽 status={r.status_code} bytes={len(r.content)}")
    data=r.json()
    rows=data if isinstance(data,list) else data.get("Data") or list(data.values())[0]
    print("列數:", len(rows)); print("欄位:", list(rows[0].keys())); print("第一列:", rows[0])
    for key in rows[0]:
        if any(k in key for k in ["名稱","品名","種類"]):
            names=Counter(str(x.get(key)) for x in rows)
            print(f"品項欄位 {key}: 共 {len(names)} 種", names.most_common(20))
except Exception as e:
    print("家禽失敗:", e)
# 毛豬：試其他端點與 UnitId
for f in ["LivestockTransData.aspx","MeatTransData.aspx","SwineTransData.aspx","PorkTransData.aspx"]:
    try:
        r=requests.get(BASE+f, params={"FOTT":"CSV","IsTransData":"1"}, timeout=20)
        print(f"\n=== 毛豬候選 {f} status={r.status_code} bytes={len(r.content)} 開頭={r.text[:120]!r}")
    except Exception as e:
        print(f"\n=== 毛豬候選 {f} 失敗 {e}")
