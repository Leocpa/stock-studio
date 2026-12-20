#!/usr/bin/env python3
"""金鑰輪替：只改 .env（或環境檔），不用改任何程式；改完重啟服務即生效。

  python scripts/rotate_key.py --generate STOCK_API_KEY       # 產生新的隨機金鑰並寫入（舊值備份到 .env.bak），新金鑰只印一次
  python scripts/rotate_key.py --set FINMIND_TOKEN            # 第三方金鑰：互動輸入（不顯示、不進 shell 歷史），寫入
  python scripts/rotate_key.py --set ANTHROPIC_API_KEY --env /etc/stockcore/env

第三方金鑰（FinMind／Anthropic）請先到官方後台「撤銷舊的、發新的」，再用 --set 寫入。
"""
import argparse
import getpass
import os
import re
import secrets
import shutil
import sys

ALLOWED = ("STOCK_API_KEY", "FINMIND_TOKEN", "ANTHROPIC_API_KEY")


def write_env(path, name, value):
    """更新（或新增）一行 NAME=value；其他行原封不動；先備份，再以暫存檔原子取代。回傳是否有舊值。"""
    if name not in ALLOWED:
        raise ValueError("只允許輪替：" + ", ".join(ALLOWED))
    if not value or re.search(r"[\r\n]", value):
        raise ValueError("金鑰不可為空或含換行")
    lines, had = [], False
    if os.path.exists(path):
        shutil.copy2(path, path + ".bak")
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    out = []
    for ln in lines:
        if re.match(r"\s*%s\s*=" % re.escape(name), ln):
            if not had:
                out.append("%s=%s" % (name, value))
            had = True
        else:
            out.append(ln)
    if not had:
        out.append("%s=%s" % (name, value))
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(out) + "\n")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)
    return had


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--generate", metavar="NAME", help="產生隨機金鑰（僅適用自己的 STOCK_API_KEY）")
    g.add_argument("--set", metavar="NAME", help="互動輸入第三方金鑰")
    ap.add_argument("--env", default=".env")
    a = ap.parse_args(argv)
    if a.generate:
        if a.generate != "STOCK_API_KEY":
            sys.exit("--generate 只能用於 STOCK_API_KEY；第三方金鑰請先到官方後台重發，再用 --set。")
        val = secrets.token_urlsafe(32)
        had = write_env(a.env, "STOCK_API_KEY", val)
        print("已%s STOCK_API_KEY（寫入 %s；舊檔備份為 %s.bak）。" % ("更新" if had else "新增", a.env, a.env))
        print("新金鑰（只顯示這一次，請貼到網頁「AI 敘述」欄位或密碼管理員）：\n" + val)
    else:
        val = getpass.getpass("貼上新的 %s（輸入時不顯示）：" % a.set).strip()
        had = write_env(a.env, a.set, val)
        print("已%s %s（寫入 %s；舊檔備份為 %s.bak）。" % ("更新" if had else "新增", a.set, a.env, a.env))
    print("下一步：重啟服務（Windows 關掉 run_api.bat 視窗再開；systemd：sudo systemctl restart stockcore；Docker：docker compose up -d --force-recreate）。")
    print("提醒：舊金鑰若曾外洩，請到發行方後台撤銷；.env.bak 內含舊金鑰，確認新金鑰可用後請刪除。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
