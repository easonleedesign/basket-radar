#!/usr/bin/env python3
import requests
BASE="https://data.moa.gov.tw/Service/OpenData/"
names=["FromM/GooseData.aspx","FromM/DuckData.aspx","FromM/PoultryData.aspx",
"GooseTransData.aspx","DuckTransData.aspx","PoultryTransData2.aspx",
"FromM/AnimalPoultryTransData.aspx","FromM/LivestockTransData.aspx",
"DataFileService.aspx?UnitId=058&IsTransData=1&FOTT=CSV",
"DataFileService.aspx?UnitId=058&IsTransData=1&FOTT=JSON"]
for n in names:
    try:
        r=requests.get(BASE+n, timeout=30)
        ok="肉鵝" in r.text or "番鴨" in r.text
        print(n, r.status_code, len(r.content), "鴨鵝資料!" if ok else r.text[:80].replace("\n"," "))
    except Exception as e:
        print(n,"失敗",e)
