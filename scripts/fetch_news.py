#!/usr/bin/env python3
"""備援新聞快照：在 GitHub Actions 上抓各新聞來源，輸出 news.json（網頁在本機中繼連不上時改讀它）。
重用 realtime_proxy.py 的 get_news／get_rss／get_mops，不另寫一套解析。"""
import json, os, sys, time, datetime
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import realtime_proxy as rp  # noqa: E402

# 與網頁 SRC 相同的 id；q＝Google 新聞查詢，rss＝一般 RSS
SOURCES = [
    {"id": "cnyes", "g": "tw", "q": "site:news.cnyes.com", "l": "zh"},
    {"id": "udn", "g": "tw", "q": "site:money.udn.com", "l": "zh"},
    {"id": "ctee", "g": "tw", "q": "site:ctee.com.tw", "l": "zh"},
    {"id": "ltn", "g": "tw", "q": "site:ec.ltn.com.tw", "l": "zh"},
    {"id": "cna", "g": "tw", "q": "site:cna.com.tw 財經 OR 股市", "l": "zh"},
    {"id": "moneydj", "g": "tw", "q": "site:moneydj.com", "l": "zh"},
    {"id": "yahoo", "g": "tw", "rss": "https://tw.stock.yahoo.com/rss?category=tw-market"},
    {"id": "technews", "g": "tech", "q": "site:technews.tw", "l": "zh"},
    {"id": "digitimes", "g": "tech", "q": "site:digitimes.com.tw", "l": "zh"},
    {"id": "reuters", "g": "intl", "q": "site:reuters.com markets OR economy OR stocks", "l": "en"},
    {"id": "bbg", "g": "intl", "q": "site:bloomberg.com markets OR economy OR stocks", "l": "en"},
    {"id": "cnbc", "g": "intl", "rss": "https://www.cnbc.com/id/100003114/device/rss/rss.html"},
    {"id": "mw", "g": "intl", "rss": "https://feeds.content.dowjones.io/public/rss/mw_topstories"},
    {"id": "nikkei", "g": "intl", "q": "site:asia.nikkei.com", "l": "en"},
]


def main():
    out = {"generated": datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S"),
           "tz": "Asia/Taipei", "sources": {}, "items": [], "mops": []}
    for s in SOURCES:
        try:
            r = rp.get_rss(s["rss"]) if s.get("rss") else rp.get_news(s["q"], s["l"], 2)
            rows = r["data"]
            out["sources"][s["id"]] = {"ok": True, "count": len(rows)}
            for x in rows:
                x["sid"] = s["id"]
                out["items"].append(x)
        except Exception as e:  # 單一來源失敗不影響其他
            out["sources"][s["id"]] = {"ok": False, "error": str(e)[:160]}
        time.sleep(0.4)
    try:
        m = rp.get_mops()
        out["mops"] = m["data"][:300]
        out["sources"]["mops"] = {"ok": True, "count": len(out["mops"])}
    except Exception as e:
        out["sources"]["mops"] = {"ok": False, "error": str(e)[:160]}
    ok = sum(1 for v in out["sources"].values() if v["ok"])
    print(f"完成：{ok}/{len(out['sources'])} 個來源成功，新聞 {len(out['items'])} 則，重訊 {len(out['mops'])} 則")
    if not out["items"] and not out["mops"]:
        print("沒有任何資料，不更新快照", file=sys.stderr)
        return 1
    with open("news.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
