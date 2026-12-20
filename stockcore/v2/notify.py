"""Telegram 通知（選用模組）。預設 Dry Run：只記錄、不對外送出。

啟用實際發送需同時滿足：環境變數 TELEGRAM_MODE=live、TELEGRAM_BOT_TOKEN、TELEGRAM_CHAT_ID 都有值。
金鑰只讀環境變數，不寫入程式、設定檔、資料庫、日誌或錯誤訊息。
規則：
  - 同一事件（股票＋策略＋交易日＋類型）只通知一次；notifications 以 (event_id, channel) 為主鍵，SENT 後不再送。
  - 只有 TRIGGERED（與停損失效、每日卡片）才通知；NEAR／WATCH 不通知。
  - 系統錯誤通知有限流（同一錯誤 key 在 error_throttle_min 內只送一次）。
  - 所有訊息都註明「研究通知、不是下單指令」。本模組不呼叫任何券商或下單介面。
"""
import json
import os
import urllib.request

from . import db as V2DB

DISCLAIMER = "※ 研究通知，非下單指令；系統不會自動下單。"


def _scrub(text, secrets):
    t = str(text)
    for s in secrets:
        if s:
            t = t.replace(s, "***")
    return t


def http_transport(token, chat_id, text, timeout=10):
    """實際送出（只有 live 模式才會被呼叫）。回傳 (ok, error_text)。"""
    url = "https://api.telegram.org/bot%s/sendMessage" % token
    body = json.dumps({"chat_id": chat_id, "text": text, "disable_web_page_preview": True}).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            j = json.loads(r.read().decode("utf-8"))
        return (True, None) if j.get("ok") else (False, "telegram 回應 ok=false")
    except Exception as ex:   # 錯誤文字可能帶 URL（含 token），由呼叫端 _scrub
        return False, "%s: %s" % (type(ex).__name__, ex)


class Telegram:
    def __init__(self, db, params, env=None, transport=None):
        self.db, self.P = db, params
        env = os.environ if env is None else env
        self.token = env.get("TELEGRAM_BOT_TOKEN") or ""
        self.chat = env.get("TELEGRAM_CHAT_ID") or ""
        self.live = (env.get("TELEGRAM_MODE") or "").lower() == "live" and bool(self.token and self.chat)
        self.transport = transport or http_transport
        self.channel = params["notify"]["channel"]

    @property
    def mode(self):
        return "live" if self.live else "dry_run"

    def _deliver(self, text):
        if not self.live:
            return "DRY_RUN", None
        ok, err = self.transport(self.token, self.chat, text)
        return ("SENT", None) if ok else ("FAILED", _scrub(err, (self.token, self.chat)))

    def send_event(self, event_id, text):
        """event_id 來自 record_signal。回傳最後狀態；已 SENT 的事件不會再送。"""
        row = self.db.execute("SELECT state FROM notifications WHERE event_id=? AND channel=?", (event_id, self.channel)).fetchone()
        if row and row["state"] == "SENT":
            return "SENT"
        state, err = self._deliver(text)
        V2DB.record_notification(self.db, event_id, self.channel, state, message=text, error=err)
        return state

    def retry_failed(self):
        """重送 FAILED 且嘗試次數未達上限者；回傳重送數。DRY_RUN 的不重送。"""
        n = 0
        mx = self.P["notify"]["max_attempts"]
        for r in self.db.execute("SELECT event_id, message, attempts FROM notifications WHERE state='FAILED' AND attempts<? AND channel=?",
                                 (mx, self.channel)).fetchall():
            self.send_event(r["event_id"], r["message"])
            n += 1
        return n

    def system_error(self, key, text, now_ts=None):
        """系統錯誤通知：限流。回傳 'SENT'|'DRY_RUN'|'FAILED'|'THROTTLED'。"""
        if not V2DB.throttle(self.db, "err:" + key, self.P["notify"]["error_throttle_min"], now_ts):
            return "THROTTLED"
        state, _ = self._deliver("⚠️ 系統異常（%s）\n%s\n%s" % (key, text, DISCLAIMER))
        return state


# ---- 訊息格式（繁體中文） ----
def _px(x):
    return "—" if x is None else ("%.2f" % x)


def format_trigger(stock_id, name, results, primary, quote):
    """results：此股票今日 TRIGGERED 的策略結果清單；primary：主策略代號。多策略合併成一則。"""
    prim = [r for r in results if r["strategy"] == primary][0]
    p = prim["plan"]
    lines = ["🔔 %s %s 觸發｜主策略 %s %s" % (stock_id, name or "", prim["strategy"], prim["name"])]
    if len(results) > 1:
        lines.append("同時成立：" + "、".join("%s %s" % (r["strategy"], r["name"]) for r in results))
    if prim.get("extra", {}).get("signalType"):
        lines.append("訊號類型：" + prim["extra"]["signalType"])
    lines.append("進場參考 %s｜停損 %s｜目標 %s｜風報比 %s" % (_px(p["entry"]), _px(p["stop"]), _px(p["target"]), _px(p["rr"])))
    lines.append("報價時間 %s（來源 %s，%s）" % (quote.get("asOf"), quote.get("source"), "即時" if quote.get("isRealtime") else "非即時"))
    lines.append("參數版本 %s・%s（V2 初始值）" % (prim["version"], prim.get("paramsHash")))
    if prim.get("invalidation"):
        lines.append("失效條件：" + "；".join(prim["invalidation"]))
    lines.append(DISCLAIMER)
    return "\n".join(lines)


def format_invalidated(stock_id, name, strategy, plan, price, quote):
    return "\n".join(["🛑 %s %s 策略 %s 失效：現價 %s 已跌破停損 %s" % (stock_id, name or "", strategy, _px(price), _px(plan.get("stop"))),
                      "報價時間 %s（來源 %s）" % (quote.get("asOf"), quote.get("source")), DISCLAIMER])


def format_cards(d, picks, watch, top_vol, new_strong, notes):
    def row(r):
        s = r["score"]
        return "%s %s｜%s 分（涵蓋率 %d%%）" % (r["id"], r.get("name") or "", s["total"], round(s["coverage"] * 100))
    lines = ["📋 %s 今日 3 主攻＋3 備選（V2 初始值，非沿用舊規則）" % d, "【主攻】"]
    lines += [row(r) for r in picks["attack"]] or ["（無符合者，不湊數）"]
    lines.append("【備選】")
    lines += [row(r) for r in picks["backup"]] or ["（無符合者，不湊數）"]
    if watch:
        lines.append("【固定追蹤】" + "、".join(watch))
    if top_vol is not None:
        lines.append("【成交金額前十】" + ("、".join("%s %s" % (r["id"], r.get("name") or "") for r in top_vol) or "資料不足"))
    if new_strong is not None:
        lines.append("【新增強勢】" + ("、".join(r["id"] for r in new_strong) or "無"))
    lines += notes
    lines.append(DISCLAIMER)
    return "\n".join(lines)
