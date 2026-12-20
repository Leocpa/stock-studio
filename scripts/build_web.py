#!/usr/bin/env python3
"""把 web/az.{css,html,js}（一鍵分析模組）注入頁面；可重複執行（以標記取代舊內容）。

  python scripts/build_web.py            # 更新 dev/index.html
  python scripts/build_web.py --promote  # 由 dev 產生穩定版 index.html（移除開發版標記）
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
rd = lambda p: open(os.path.join(ROOT, p), encoding="utf-8").read()  # noqa: E731

TAB = '<!--AZ:TAB--><button class="tab" data-tab="az">一鍵分析</button><!--/AZ:TAB-->'
VIEW_RE = re.compile(r"<!--AZ:VIEW-->.*?<!--/AZ:VIEW-->", re.S)
TAB_RE = re.compile(r"<!--AZ:TAB-->.*?<!--/AZ:TAB-->", re.S)
JS_RE = re.compile(r"<!--AZ:JS-->.*?<!--/AZ:JS-->", re.S)


def build(html):
    view = "<!--AZ:VIEW--><style>\n" + rd("web/az.css") + "</style>\n" + rd("web/az.html") + "<!--/AZ:VIEW-->"
    js = "<!--AZ:JS--><script>\n" + rd("web/az.js") + "</script><!--/AZ:JS-->"
    sub = lambda rx, new, s: rx.sub(lambda m: new, s)  # noqa: E731
    if TAB_RE.search(html):
        html = sub(TAB_RE, TAB, html)
    else:
        anchor = '<button class="tab active" data-tab="analysis">技術 × 基本面報告</button>'
        assert anchor in html, "找不到分頁列錨點"
        html = html.replace(anchor, anchor + TAB, 1)
    if VIEW_RE.search(html):
        html = sub(VIEW_RE, view, html)
    else:
        anchor = '<div class="tabview" id="view-news">'
        assert anchor in html, "找不到 view-news 錨點"
        html = html.replace(anchor, view + "\n" + anchor, 1)
    if JS_RE.search(html):
        html = sub(JS_RE, js, html)
    else:
        assert html.rstrip().endswith("</body></html>"), "頁尾格式不符"
        html = html.rstrip()[: -len("</body></html>")] + js + "\n</body></html>\n"
    return html


def promote(html):
    html = re.sub(r"<!--DEV-META-->.*?<!--/DEV-META-->", "", html, flags=re.S)
    html = re.sub(r"<!--DEV-BANNER-->.*?(?=\n<div class=\"shell\">)", "", html, flags=re.S)
    return html.replace("<title>【開發版】", "<title>")


if __name__ == "__main__":
    dev = os.path.join(ROOT, "dev", "index.html")
    if "--promote" in sys.argv:
        out = promote(open(dev, encoding="utf-8").read())
        assert "開發版" not in out.split("</head>")[0] and "DEV-" not in out
        open(os.path.join(ROOT, "index.html"), "w", encoding="utf-8").write(out)
        print("promoted dev -> index.html (%d bytes)" % len(out))
    else:
        out = build(open(dev, encoding="utf-8").read())
        open(dev, "w", encoding="utf-8").write(out)
        print("built dev/index.html (%d bytes)" % len(out))
