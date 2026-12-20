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


V2_TABS = [("v2radar", "選股雷達"), ("v2picks", "今日3＋3"), ("v2monitor", "盤中監控"), ("v2bt", "策略回測"), ("v2notify", "通知紀錄"), ("v2health", "系統健康")]
V2_TAB = "<!--V2:TAB-->" + "".join('<button class="tab" data-tab="%s">%s</button>' % t for t in V2_TABS) + "<!--/V2:TAB-->"
V2_TAB_RE = re.compile(r"<!--V2:TAB-->.*?<!--/V2:TAB-->", re.S)
V2_VIEW_RE = re.compile(r"<!--V2:VIEW-->.*?<!--/V2:VIEW-->", re.S)
V2_JS_RE = re.compile(r"<!--V2:JS-->.*?<!--/V2:JS-->", re.S)


def build_v2(html):
    """V2 六個分頁：與 AZ 同樣以標記注入，可重複執行。"""
    sub = lambda rx, new, s: rx.sub(lambda m: new, s)  # noqa: E731
    if V2_TAB_RE.search(html):
        html = sub(V2_TAB_RE, V2_TAB, html)
    else:
        assert "<!--/AZ:TAB-->" in html
        html = html.replace("<!--/AZ:TAB-->", "<!--/AZ:TAB-->" + V2_TAB, 1)
    view = "<!--V2:VIEW--><style>\n" + rd("web/v2.css") + "</style>\n" + rd("web/v2.html") + "<!--/V2:VIEW-->"
    if V2_VIEW_RE.search(html):
        html = sub(V2_VIEW_RE, view, html)
    else:
        anchor = '<div class="tabview" id="view-news">'
        assert anchor in html
        html = html.replace(anchor, view + "\n" + anchor, 1)
    js = "<!--V2:JS--><script>\n" + rd("web/v2.js") + "</script><!--/V2:JS-->"
    if V2_JS_RE.search(html):
        html = sub(V2_JS_RE, js, html)
    else:
        assert html.rstrip().endswith("</body></html>")
        html = html.rstrip()[: -len("</body></html>")] + js + "\n</body></html>\n"
    return html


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
    return build_v2(html)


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
