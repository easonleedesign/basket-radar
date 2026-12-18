#!/usr/bin/env python3
"""探測肉類/魚類資料集：欄位、品項數、單位。台灣網路執行。"""
import csv, io, sys
from collections import Counter
try:
    import requests
except ImportError:
    sys.exit("請先 pip install requests")
BASE="https://data.moa.gov.tw/Service/OpenData/FromM/"
CANDIDATES={
 "漁產品": ["AquaticTransData.aspx"],
 "家禽": ["PoultryTransData.aspx","AnimalTransData.aspx"],
 "毛豬": ["HogTransData.aspx","PigTransData.aspx"],
}
for label, files in CANDIDATES.items():
    for f in files:
        url=BASE+f
        try:
            r=requests.get(url, params={"FOTT":"CSV","IsTransData":"1"}, timeout=30)
            print(f"\n=== {label} {f} status={r.status_code} bytes={len(r.content)}")
            if r.status_code!=200 or len(r.content)<100: continue
            text=r.content.decode("utf-8-sig", errors="replace")
            rows=list(csv.DictReader(io.StringIO(text)))
            if not rows: print("無資料列，開頭:", text[:200]); continue
            print("欄位:", list(rows[0].keys()))
            print("列數:", len(rows))
            print("第一列:", rows[0])
            # 猜品名欄位
            for key in rows[0]:
                if any(k in key for k in ["名稱","品名","魚貨","作物"]):
                    names=Counter(r2[key] for r2 in rows if r2.get(key))
                    print(f"品項欄位 {key}: 共 {len(names)} 種，前20:", names.most_common(20))
            break
        except Exception as e:
            print(f"\n=== {label} {f} 失敗: {e}")
