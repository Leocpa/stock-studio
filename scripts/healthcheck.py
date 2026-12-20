#!/usr/bin/env python3
"""健康檢查：Docker HEALTHCHECK、systemd、Windows 工作排程、監控服務都用它。

  python scripts/healthcheck.py                         # 檢查 http://127.0.0.1:8765
  python scripts/healthcheck.py --url https://api.example.com --deep
  結束碼 0＝健康；1＝不健康（stderr 說明原因）。--deep 另外確認代碼解析（不打外部資料源，不耗 FinMind 額度）。
"""
import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request


def get(url, timeout):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "stockcore-healthcheck"}), timeout=timeout) as r:
        return r.status, json.loads(r.read().decode("utf-8"))


def check(base, deep=False, timeout=5, min_version=None):
    """回傳 (ok, 訊息)。"""
    base = base.rstrip("/")
    try:
        st, j = get(base + "/api/v1/health", timeout)
    except urllib.error.URLError as e:
        return False, "連不上 %s：%s" % (base, getattr(e, "reason", e))
    except Exception as e:  # noqa
        return False, "健康檢查失敗：%s: %s" % (type(e).__name__, e)
    if st != 200 or not j.get("ok") or j.get("service") != "stockcore-api":
        return False, "回應不符：HTTP %s %s" % (st, json.dumps(j, ensure_ascii=False)[:200])
    if min_version and tuple(map(int, str(j.get("version", "0")).split("."))) < tuple(map(int, min_version.split("."))):
        return False, "版本過舊：%s < %s" % (j.get("version"), min_version)
    msg = "OK v%s，已運行 %s 秒；FinMind token：%s；AI 代理：%s；驗證：%s" % (
        j.get("version"), j.get("uptimeSec"), "有" if j.get("finmindToken") else "無（匿名額度）", "啟用" if j.get("aiProxy") else "未啟用", j.get("auth"))
    if deep:
        try:
            st, j2 = get(base + "/api/v1/symbol?q=" + urllib.parse.quote("2330"), timeout + 10)
        except urllib.error.HTTPError as e:
            return False, "代碼解析回 HTTP %s（若啟用 --require-key 請改用 --url 指到有授權的路徑）" % e.code
        except Exception as e:  # noqa
            return False, "代碼解析失敗：%s" % e
        if not (j2.get("ok") and j2["data"]["id"] == "2330"):
            return False, "代碼解析結果不對：%s" % json.dumps(j2, ensure_ascii=False)[:200]
        msg += "；代碼解析正常"
    return True, msg


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8765")
    ap.add_argument("--deep", action="store_true")
    ap.add_argument("--timeout", type=float, default=5)
    ap.add_argument("--min-version")
    a = ap.parse_args(argv)
    ok, msg = check(a.url, a.deep, a.timeout, a.min_version)
    (sys.stdout if ok else sys.stderr).write(msg + "\n")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
