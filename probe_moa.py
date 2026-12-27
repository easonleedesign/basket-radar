#!/usr/bin/env python3
"""
本週菜籃雷達 — data.moa.gov.tw 連線一鍵診斷（只用標準函式庫）

用法（把這個檔案放進 ~/Desktop/food_market 後）：
  cd ~/Desktop/food_market
  python3 probe_moa.py

跑完把整段輸出貼回聊天室即可。腳本不會改任何資料、不寫 DB，
只做連線測試；代理網址若含帳密會自動遮蔽。
"""
from __future__ import annotations

import os
import re
import socket
import ssl
import sys
import time
import urllib.error
import urllib.request

HOST = "data.moa.gov.tw"
ENDPOINT = (
    "https://data.moa.gov.tw/Service/OpenData/FromM/FarmTransData.aspx"
    "?FOTT=CSV&IsTransData=1&UnitId=037&$top=1"
)
TIMEOUT = 8
lines: list[str] = []


def out(s: str = "") -> None:
    print(s, flush=True)
    lines.append(s)


def redact(url: str) -> str:
    return re.sub(r"://[^/@]+@", "://***@", url)


def timed(label: str, fn):
    t0 = time.time()
    try:
        result = fn()
        out(f"[OK]   {label}: {result}（{time.time()-t0:.1f}s）")
        return result
    except Exception as e:  # 診斷用途：印出完整例外鏈，fetch_archive 只印類別名會藏原因
        chain = []
        cur: BaseException | None = e
        while cur is not None:
            chain.append(f"{type(cur).__name__}: {cur}")
            cur = cur.__cause__ or cur.__context__
            if len(chain) > 3:
                break
        out(f"[FAIL] {label}: " + " <- ".join(chain) + f"（{time.time()-t0:.1f}s）")
        return None


def https_get(url: str, ua: str, use_proxy_env: bool) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": ua})
    if use_proxy_env:
        opener = urllib.request.build_opener()  # 吃環境變數代理
    else:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=TIMEOUT) as r:
        body = r.read(200)
        return f"HTTP {r.status}, 前200bytes={len(body)}"


def main() -> None:
    out("=== MOA 連線診斷 ===")
    out(f"Python {sys.version.split()[0]}")

    proxies = {k: redact(v) for k, v in os.environ.items()
               if k.lower() in ("http_proxy", "https_proxy", "all_proxy", "no_proxy")}
    has_proxy = any(k.lower() in ("http_proxy", "https_proxy", "all_proxy") for k in proxies)
    out(f"代理環境變數: {proxies if proxies else '（無）'}")

    infos = timed("DNS 解析 data.moa.gov.tw",
                  lambda: sorted({i[4][0] for i in socket.getaddrinfo(HOST, 443)}))
    ip = None
    if infos:
        v4 = [i for i in infos if ":" not in i]
        ip = (v4 or infos)[0]

    if ip:
        def tcp():
            with socket.create_connection((ip, 443), timeout=TIMEOUT):
                return f"TCP {ip}:443 連通"
        timed("TCP 連線", tcp)

        def tls():
            ctx = ssl.create_default_context()
            with socket.create_connection((ip, 443), timeout=TIMEOUT) as s:
                with ctx.wrap_socket(s, server_hostname=HOST) as ss:
                    return f"TLS {ss.version()}, cipher={ss.cipher()[0]}"
        timed("TLS 握手 (SNI=data.moa.gov.tw)", tls)

    timed("HTTPS 首頁（直連，不走代理）",
          lambda: https_get(f"https://{HOST}/", "Mozilla/5.0", False))
    timed("HTTPS 實際資料端點（直連，BasketRadar UA）",
          lambda: https_get(ENDPOINT, "BasketRadar/1.0 (personal portfolio; MOA open data; daily archive)", False))
    if has_proxy:
        timed("HTTPS 實際資料端點（走代理環境變數）",
              lambda: https_get(ENDPOINT, "BasketRadar/1.0", True))
    timed("對照組 HTTPS example.com（直連）",
          lambda: https_get("https://example.com/", "Mozilla/5.0", False))

    try:
        import requests
    except ImportError:
        out("requests 未安裝，略過 requests 對照")
    else:
        def req_get(trust_env: bool):
            s = requests.Session()
            s.trust_env = trust_env
            r = s.get(ENDPOINT, timeout=TIMEOUT,
                      headers={"User-Agent": "BasketRadar/1.0 (personal portfolio; MOA open data; daily archive)"})
            return f"HTTP {r.status_code}, {len(r.content)} bytes"
        timed("requests 端點 trust_env=False（直連）", lambda: req_get(False))
        if has_proxy:
            timed("requests 端點 trust_env=True（fetch_archive 現況）", lambda: req_get(True))

    out("=== 判讀提示 ===")
    out("端點直連 OK、走代理 FAIL → 代理在擋，修法是關代理或讓程式不吃代理。")
    out("TCP/TLS 就 FAIL、example.com OK → 本機網路或站台擋你這個 IP，換網路（如手機熱點）再跑一次對照。")
    out("全部 FAIL 含 example.com → 本機整體連外問題，先查 Wi-Fi/VPN。")
    out("端點直連與 requests 都 OK → 連線已恢復，直接重跑 fetch_archive.py --daily。")


if __name__ == "__main__":
    main()
