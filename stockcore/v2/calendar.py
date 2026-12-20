"""交易日曆與盤中階段（Asia/Taipei）。

休市日每年不同：這裡不寫死、也不推估。來源只有兩種：
  1) config/tw_calendar.json（使用者或 smoke 工作更新）：{"years":[2026,2027], "holidays":["2026-12-25", ...]}
  2) 證交所 OpenAPI holidaySchedule（parse_twse_holidays 解析；格式為依文件與常見回應撰寫，需用 smoke-live 實測）
is_trading_day 回 True / False / None：None＝該年度休市資料未載入，無法確認 → 呼叫端必須視為「不得發訊號」。
"""
import datetime as dt
import json
import os


def _d(x):
    return x if isinstance(x, dt.date) and not isinstance(x, dt.datetime) else (x.date() if isinstance(x, dt.datetime) else dt.date.fromisoformat(x))


def parse_twse_holidays(rows):
    """rows：OpenAPI 回傳的 list[dict]（欄位 Date，民國 7 碼 '1150101' 或西元 8 碼 '20260101'）。
    只收「休市」性質的列：名稱或說明含『結算』『補假』『放假』『休市』『國慶』『春節』等字樣不在此判斷，
    因為結算日也列在表中但仍有交易；有說明『市場無交易』的才算休市，缺說明時保守視為休市並標 uncertain。"""
    days, uncertain = set(), []
    for r in rows or []:
        s = str(r.get("Date") or r.get("date") or "").strip()
        try:
            if len(s) == 7:
                d = dt.date(int(s[:3]) + 1911, int(s[3:5]), int(s[5:7]))
            elif len(s) == 8:
                d = dt.date(int(s[:4]), int(s[4:6]), int(s[6:8]))
            else:
                continue
        except ValueError:
            continue
        desc = "%s %s" % (r.get("Name") or "", r.get("Description") or "")
        if "無交易" in desc or "休市" in desc or "市場無" in desc:
            days.add(d)
        elif "最後交易日" in desc or "開始交易" in desc or "照常" in desc:
            continue  # 資訊列（例如農曆年前最後交易日），不是休市
        else:
            days.add(d)
            uncertain.append(d.isoformat())
    return days, uncertain


class TradingCalendar:
    def __init__(self, holidays=(), years=()):
        self.holidays = {_d(h) for h in holidays}
        self.years = set(int(y) for y in years)

    @classmethod
    def from_file(cls, path=None):
        path = path or os.environ.get("TW_CALENDAR") or "config/tw_calendar.json"
        if not os.path.exists(path):
            return cls()
        with open(path, encoding="utf-8") as f:
            j = json.load(f)
        return cls(j.get("holidays", []), j.get("years", []))

    def is_trading_day(self, d):
        d = _d(d)
        if d.weekday() >= 5:
            return False
        if d in self.holidays:
            return False
        if d.year not in self.years:
            return None          # 平日但該年休市表未載入：無法確認
        return True

    def reason(self, d):
        d = _d(d)
        v = self.is_trading_day(d)
        if v is True:
            return "交易日"
        if v is False:
            return "週末" if d.weekday() >= 5 else "休市日"
        return "%d 年休市日未載入，無法確認是否交易日" % d.year


def _hm(s):
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def phase_of(t, cal, params=None):
    """依台北時間 t 與日曆回傳盤中階段。
    non_trading｜unknown_day｜preopen（<09:00）｜observe（09:00–09:15）｜entry（09:15–10:30，唯一允許新進場）｜
    risk_only（10:30–13:20，只做風險監控）｜close_check（13:20–13:30）｜after（13:30 後）"""
    ex = (params or {}).get("execution", {"entry_start": "09:15", "entry_end": "10:30", "risk_review": "13:20"})
    v = cal.is_trading_day(t.date())
    if v is False:
        return "non_trading"
    if v is None:
        return "unknown_day"
    m = t.hour * 60 + t.minute
    if m < 9 * 60:
        return "preopen"
    if m < _hm(ex["entry_start"]):
        return "observe"
    if m < _hm(ex["entry_end"]):
        return "entry"
    if m < _hm(ex["risk_review"]):
        return "risk_only"
    if m < 13 * 60 + 30:
        return "close_check"
    return "after"


def may_signal_new_entry(t, cal, params=None):
    """只有 entry 階段（且早於 no_chase_after）才允許新的進場訊號。"""
    ex = (params or {}).get("execution", {"no_chase_after": "13:00"})
    return phase_of(t, cal, params) == "entry" and t.hour * 60 + t.minute < _hm(ex.get("no_chase_after", "13:00"))
