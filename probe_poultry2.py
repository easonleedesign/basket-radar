#!/usr/bin/env python3
"""探測鴨鵝土雞資料集端點。"""
import requests
BASE="https://data.moa.gov.tw/Service/OpenData/FromM/"
for f in ["PoultryTransData2.aspx","DuckTransData.aspx","GooseTransData.aspx",
          "NativeChickenTransData.aspx","ChickenTransData.aspx","Poultry2TransData.aspx"]:
    try:
        r=requests.get(BASE+f, timeout=30)
        print(f, r.status_code, len(r.content), r.text[:200].replace("\n"," "))
    except Exception as e:
        print(f, "失敗", e)
# PoultryTransData 帶 UnitId 試不同資料集
for uid in ["028","029","030","031","032"]:
    try:
        r=requests.get(BASE+"PoultryTransData.aspx", params={"UnitId":uid,"IsTransData":"1"}, timeout=30)
        print("Poultry UnitId",uid, r.status_code, len(r.content), r.text[:200].replace("\n"," "))
    except Exception as e:
        print("Poultry UnitId",uid,"失敗",e)
