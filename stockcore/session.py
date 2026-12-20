"""台股交易時段與「是否即時」判斷。

國定假日每年不同，這裡不寫死假日表；改用資料本身判斷：
報價日期要等於今天（台北）、在盤中時段、有成交價、且資料時間不太舊，才算即時。
否則一律標為「非即時」，由呼叫端顯示為收盤價／昨收，不得冒充即時。
"""
import datetime as dt

TZ_OFFSET = 8  # 台北 UTC+8，無日光節約


def now_tw(utc_now=None):
    u = utc_now or dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    return u + dt.timedelta(hours=TZ_OFFSET)


def session_of(t):
    """依台北時間 t 回傳 preopen | open | closing_auction | closed | weekend"""
    if t.weekday() >= 5:
        return "weekend"
    hm = t.hour * 60 + t.minute
    if hm < 8 * 60 + 30:
        return "closed"
    if hm < 9 * 60:
        return "preopen"
    if hm < 13 * 60 + 25:
        return "open"
    if hm < 13 * 60 + 35:
        return "closing_auction"
    return "closed"


def classify_quote(q_date, q_time, last_price, tw_now, max_age_sec=180):
    """q_date 'YYYYMMDD'，q_time 'HH:MM:SS'。回傳 dict(isRealtime, session, ageSec, label)。"""
    sess = session_of(tw_now)
    today = tw_now.strftime("%Y%m%d")
    age = None
    try:
        qt = dt.datetime.strptime(q_date + q_time, "%Y%m%d%H:%M:%S")
        age = max(0, int((tw_now - qt).total_seconds()))
    except (TypeError, ValueError):
        pass
    live = (sess in ("open", "closing_auction") and q_date == today and last_price is not None
            and age is not None and age <= max_age_sec)
    if live:
        label = "即時"
    elif sess in ("open", "closing_auction") and q_date == today and last_price is not None:
        label = "延遲（資料已 %s 秒未更新）" % age if age is not None else "延遲"
    elif last_price is None:
        label = "尚無成交"
    else:
        label = "收盤價（非即時）" if q_date == today else "前一交易日收盤價（非即時）"
    return {"isRealtime": bool(live), "session": sess, "ageSec": age, "label": label}


def expected_last_trading_date(t):
    """粗估「目前應已有的最新日 K 日期」（不含國定假日；假日會讓資料看起來偏舊，只發警告）。"""
    d = t.date()
    after_close = t.hour * 60 + t.minute >= 14 * 60 + 30
    if d.weekday() < 5 and after_close:
        return d
    d -= dt.timedelta(days=1)
    while d.weekday() >= 5:
        d -= dt.timedelta(days=1)
    return d
