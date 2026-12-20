"""
跨領域同步度 —— 宏觀系統判斷：壓力是不是從多條管道「同時、持續」傳過來

4 個「原因」領域（算入同步度，分母 4）：
  國債      2Y／10Y 十日上升、MOVE 高檔且上升
  信用      整體 HY 或 單 B／BB／BBB 較前一週中位數擴大（信用分層邏輯）
  短期資金  SOFR−IORB、SOFR 第 99 百分位−IORB、常備回購 SRF（排除月底、繳稅日）
  美元      DXY 十日上升、日圓十日急升（套利平倉）
情緒層（不算入同步度，用來看背離）：VIX、CNN 恐懼與貪婪

輸出：
  每天每個領域「惡化中」與否 → 同步度、持續天數、燈號
  時間軸：每個領域這一輪從哪一天開始惡化（傳染順序）
  背離矩陣：同步度 × 情緒
  資金流向轉變（底部訊號）：同步度曾 ≥ 3 後降到 ≤ 1 並維持、信用由上往下收斂、MMF 連續流出

純函式、不連網。只在 liquidity-dashboard 計算；us-sector-weekly（資金足跡週報）直接讀 docs/watch_data.json 的 sync 欄位，
改門檻只要改這裡（週報頁面上的門檻說明文字要一起改）。
"""
from datetime import date

SYNC_RULES = {
    "n_days": 60,              # 時間軸與持續天數看最近 60 個交易日
    "carry_days": 2,           # 序列還沒公布最新一天時，最多沿用幾個交易日前的判斷
    # 國債
    "rate_win": 10, "rate_up_bp": 15,
    "move_hot_pct": 80, "move_win": 10,
    # 信用（與 credit_tiers 一致）
    "credit_pct": 5.0, "credit_bp": 5.0,
    # 短期資金（百分點）
    "sofr_iorb": 0.05, "sofr99_iorb": 0.15, "srf_b": 5.0,
    # 美元（%）
    "fx_win": 10, "dxy_up_pct": 2.0, "jpy_up_pct": 3.0,
    # 燈號（分母 4）
    "yellow_n": 2, "yellow_days": 3,
    "red_n": 3, "red_days_at_yellow_n": 5,
    # 情緒
    "vix_panic": 25, "fg_panic": 25, "fg_greed": 75,
    # 資金流向轉變
    "turn_peak_n": 3, "turn_low_n": 1, "turn_days": 5, "turn_lookback": 60,
    "mmf_weeks": 2,
}

DOMAINS = [
    ("rates", "國債", "利率與期限溢價"),
    ("credit", "信用", "企業融資成本"),
    ("funding", "短期資金", "銀行間資金水管"),
    ("usd", "美元", "全球美元與套利平倉"),
]
LIGHT_NAME = {"none": "未同步", "info": "局部同步", "yellow": "同步惡化", "red": "系統性同步"}


# ---------------- 小工具 ----------------
def _median(xs):
    s = sorted(xs)
    n = len(s)
    return None if not n else (s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2)


def _idx(s):
    return {d: i for i, (d, _) in enumerate(s)}


def _ffill(s, dates):
    """把序列對齊到 dates（往前補值）"""
    out, k, cur = {}, 0, None
    for d in dates:
        while k < len(s) and s[k][0] <= d:
            cur = s[k][1]
            k += 1
        out[d] = cur
    return out


def _chg_at(s, ix, i, n):
    """序列 s 在第 i 筆相對 n 筆前的變化"""
    if i is None or i - n < 0:
        return None
    return s[i][1] - s[i - n][1]


def _week_move(s, i):
    """第 i 筆 vs 前一週（i-9..i-5）中位數 → (bp, %)"""
    if i is None or i < 9:
        return None, None
    base = _median([v for _, v in s[i - 9:i - 4]])
    now = s[i][1]
    return (now - base) * 100, ((now / base - 1) * 100 if base else None)


def _pct_rank(vals, x):
    if not vals:
        return None
    return (sum(1 for v in vals if v < x) + 0.5 * sum(1 for v in vals if v == x)) / len(vals) * 100


def calendar_noise(d):
    """資金面的日曆雜訊：月底月初、繳稅日（1／4／6／9／12 月 15–16 日）"""
    day, m = int(d[8:10]), int(d[5:7])
    return day >= 28 or day <= 2 or (m in (1, 4, 6, 9, 12) and day in (15, 16))


# ---------------- 每個領域每天的判斷 ----------------
def rates_flag(d, y2, y10, move, R):
    hits = []
    for nm, s in (("2Y", y2), ("10Y", y10)):
        ix = _idx(s)
        c = _chg_at(s, ix, ix.get(d), R["rate_win"])
        if c is not None and c * 100 >= R["rate_up_bp"]:
            hits.append(f"{nm} 十日 +{c * 100:.0f}bp")
    ix = _idx(move)
    i = ix.get(d)
    if i is not None and i >= R["move_win"]:
        p = _pct_rank([v for _, v in move[max(0, i - 251):i + 1]], move[i][1])
        c = move[i][1] - move[i - R["move_win"]][1]
        if p >= R["move_hot_pct"] and c > 0:
            hits.append(f"MOVE 一年 {p:.0f}% 且上升")
    have = any(_idx(s).get(d) is not None for s in (y2, y10))
    return (bool(hits) if have else None), hits


def credit_flag(d, tiers, R):
    """tiers: {"整體 HY": s, "單 B": s, "BB": s, "BBB": s}"""
    hits, have = [], False
    for nm, s in tiers.items():
        i = _idx(s).get(d)
        if i is None:
            continue
        have = True
        bp, pct = _week_move(s, i)
        if pct is not None and pct >= R["credit_pct"] and bp >= R["credit_bp"]:
            hits.append(f"{nm} 較前一週中位數 +{pct:.1f}%")
    return (bool(hits) if have else None), hits


def funding_flag(d, sofr_iorb, sofr99_iorb, srf, R):
    if calendar_noise(d):
        return False, ["月底／繳稅日，不計"]
    hits, have = [], False
    for nm, s, th, fmt in (("SOFR−IORB", sofr_iorb, R["sofr_iorb"], "{:+.0f}bp"),
                           ("SOFR 99 百分位−IORB", sofr99_iorb, R["sofr99_iorb"], "{:+.0f}bp")):
        v = dict(s).get(d)
        if v is None:
            continue
        have = True
        if v >= th:
            hits.append(f"{nm} " + fmt.format(v * 100))
    v = dict(srf).get(d)
    if v is not None:
        have = True
        if v >= R["srf_b"]:
            hits.append(f"SRF {v:.1f}B")
    return (bool(hits) if have else None), hits


def usd_flag(d, dxy, usdjpy, R):
    hits, have = [], False
    ix = _idx(dxy)
    i = ix.get(d)
    if i is not None and i >= R["fx_win"]:
        have = True
        c = (dxy[i][1] / dxy[i - R["fx_win"]][1] - 1) * 100
        if c >= R["dxy_up_pct"]:
            hits.append(f"DXY 十日 +{c:.1f}%")
    ix = _idx(usdjpy)
    i = ix.get(d)
    if i is not None and i >= R["fx_win"]:
        have = True
        c = (usdjpy[i][1] / usdjpy[i - R["fx_win"]][1] - 1) * 100   # 下跌＝日圓升值
        if c <= -R["jpy_up_pct"]:
            hits.append(f"日圓十日升值 {-c:.1f}%")
    return (bool(hits) if have else None), hits


# ---------------- 還沒公布的序列：沿用前一個交易日 ----------------
def carry_date(s, d, dates, max_days):
    """序列 s 在 d 日該用哪一天的資料：d 有資料→d；還沒公布（s 最後一筆早於 d）→最後一筆，
    但落後超過 max_days 個交易日就不沿用（回傳 None）。歷史中間的缺口不補，回傳 d 交給原本的規則處理。"""
    if not s:
        return None
    last = s[-1][0]
    if last >= d:
        return d
    return last if sum(1 for x in dates if last < x <= d) <= max_days else None


def day_flags(d, S, R, asof):
    """每個領域當天的判斷，各序列可用不同日期的資料。
    S：y2、y10、move、credit{名稱: 序列}、sofr_iorb、sofr99_iorb、srf、dxy、usdjpy
    asof(序列名稱, 序列) → 該用的日期，None＝沒有可用資料
    回傳 {領域: {"on", "why", "asof"（用到的最舊資料日）, "missing"（沒有可用資料的序列）}}"""
    parts = {
        "rates": [("2Y", S["y2"], lambda e, s: rates_flag(e, s, [], [], R)),
                  ("10Y", S["y10"], lambda e, s: rates_flag(e, [], s, [], R)),
                  ("MOVE", S["move"], lambda e, s: rates_flag(e, [], [], s, R))],
        "credit": [(nm, s, lambda e, s, nm=nm: credit_flag(e, {nm: s}, R)) for nm, s in S["credit"].items()],
        "funding": [("SOFR", S["sofr_iorb"], lambda e, s: funding_flag(e, s, [], [], R)),
                    ("SOFR 99 百分位", S["sofr99_iorb"], lambda e, s: funding_flag(e, [], s, [], R)),
                    ("SRF", S["srf"], lambda e, s: funding_flag(e, [], [], s, R))],
        "usd": [("DXY", S["dxy"], lambda e, s: usd_flag(e, s, [], R)),
                ("USD/JPY", S["usdjpy"], lambda e, s: usd_flag(e, [], s, R))],
    }
    out = {}
    for k, ps in parts.items():
        if k == "funding" and calendar_noise(d):
            on, why = funding_flag(d, [], [], [], R)
            out[k] = {"on": on, "why": why, "asof": d, "missing": []}
            continue
        have, hits, used, missing = False, [], [], []
        for nm, s, fn in ps:
            e = asof(nm, s)
            if e is None:
                missing.append(nm)
                continue
            on, why = fn(e, s)
            used.append(e)
            have = have or on is not None
            if not (k == "funding" and calendar_noise(e)):   # 沿用到月底／繳稅日的讀數也不計
                hits += why
        out[k] = {"on": bool(hits) if have else None, "why": hits, "asof": min(used) if used else None, "missing": missing}
    return out


# ---------------- 主函式 ----------------
def evaluate_sync(dates, y2, y10, move, credit_tiers_series, sofr_iorb, sofr99_iorb, srf,
                  dxy, usdjpy, vix=None, fg=None, credit_result=None, mmf_rows=None, R=SYNC_RULES):
    """dates：美股交易日（由舊到新）。各序列為 [[日期, 值]]。
    credit_result：credit_tiers.evaluate_tiers 的結果（資金流向轉變要看信用由上往下收斂）。
    mmf_rows：[{"date", "total", "institutional"}]（週資料）。
    最新一天還沒公布的序列沿用前一個交易日（見 carry_date）；隔天資料到齊後重算，歷史會自動更正。"""
    S = {"y2": y2, "y10": y10, "move": move, "credit": credit_tiers_series, "sofr_iorb": sofr_iorb,
         "sofr99_iorb": sofr99_iorb, "srf": srf, "dxy": dxy, "usdjpy": usdjpy}
    dates = [d for d in dates][-(R["n_days"] + R["turn_lookback"]):]
    days = []
    for d in dates:
        f = day_flags(d, S, R, lambda nm, s: carry_date(s, d, dates, R["carry_days"]))
        n = sum(1 for k in f if f[k]["on"])
        days.append({"d": d, "n": n, "flags": {k: v["on"] for k, v in f.items()}, "why": {k: v["why"] for k, v in f.items()},
                     "asof": {k: v["asof"] for k, v in f.items()}, "missing": {k: v["missing"] for k, v in f.items()}})

    def streak(cond):
        k = 0
        for x in reversed(days):
            if not cond(x):
                break
            k += 1
        return k

    today = days[-1] if days else {"n": 0, "flags": {}, "why": {}, "asof": {}, "missing": {}, "d": None}
    s_y = streak(lambda x: x["n"] >= R["yellow_n"])
    if today["n"] >= R["red_n"] or s_y >= R["red_days_at_yellow_n"]:
        light = "red"
    elif s_y >= R["yellow_days"]:
        light = "yellow"
    elif today["n"] >= R["yellow_n"]:
        light = "info"
    else:
        light = "none"

    # 時間軸：最近 n_days 天，每個領域的連續惡化區段（容許中間 1 天空白）
    show = days[-R["n_days"]:]
    timeline, starts = {}, {}
    for k, _, _ in DOMAINS:
        segs, cur, gap = [], None, 0
        for x in show:
            on = x["flags"].get(k)
            if on:
                if cur is None:
                    cur = [x["d"], x["d"]]
                cur[1], gap = x["d"], 0
            elif cur is not None:
                gap += 1
                if gap > 1:
                    segs.append(cur)
                    cur, gap = None, 0
        if cur is not None:
            segs.append(cur)
        timeline[k] = segs
        if segs and today["flags"].get(k):
            starts[k] = segs[-1][0]
    order = sorted(starts, key=lambda k: starts[k])
    name = {k: n for k, n, _ in DOMAINS}
    contagion = " → ".join(f"{name[k]}（{starts[k][5:].replace('-', '/')} 起）" for k in order) if order else ""

    # 情緒層與背離矩陣
    vix_v = vix[-1][1] if vix else None
    fg_v = fg[-1][1] if fg else None
    panic = (vix_v is not None and vix_v >= R["vix_panic"]) or (fg_v is not None and fg_v <= R["fg_panic"])
    greed = fg_v is not None and fg_v >= R["fg_greed"]
    high = today["n"] >= R["yellow_n"]
    if high and panic:
        quad = ("full", "全面危機", "恐慌有基本面撐腰：不接刀")
    elif high:
        quad = ("complacent", "系統惡化、市場還平靜", "最危險的組合：系統在惡化但情緒未反應" + ("（還在貪婪區）" if greed else ""))
    elif panic:
        quad = ("event", "事件衝擊型", "情緒恐慌但水管與信用沒壞：歷史上常是修復快的買點")
    else:
        quad = ("normal", "正常", "系統與情緒都沒有明顯壓力")

    # 資金流向轉變（底部訊號）
    look = days[-R["turn_lookback"]:]
    peak = max((x["n"] for x in look), default=0)
    low_streak = streak(lambda x: x["n"] <= R["turn_low_n"])
    c1 = peak >= R["turn_peak_n"] and low_streak >= R["turn_days"]
    c2 = None
    if credit_result and credit_result.get("tiers"):
        mv = {t["id"]: t.get("move") for t in credit_result["tiers"]}
        c2 = mv.get("ccc") == "tight" and mv.get("bb") != "widen" and mv.get("bbb") != "widen" and mv.get("b") != "widen"
    c3, mmf_txt = None, "MMF 資料不足"
    rows = sorted(mmf_rows or [], key=lambda r: r["date"])
    if len(rows) > R["mmf_weeks"]:
        last = rows[-(R["mmf_weeks"] + 1):]
        chg_t = [b["total"] - a["total"] for a, b in zip(last, last[1:])]
        chg_i = [(b.get("institutional") or 0) - (a.get("institutional") or 0) for a, b in zip(last, last[1:])]
        seasonal = any(_tax_or_qend_week(r["date"]) for r in last[1:])
        c3 = all(x < 0 for x in chg_t) and sum(chg_i) < 0 and not seasonal
        mmf_txt = (f"近 {R['mmf_weeks']} 週總額 " + "、".join(f"{x:+.1f}" for x in chg_t) + " B（機構 "
                   + f"{sum(chg_i):+.1f} B）" + ("；含繳稅季／季底週，不採計" if seasonal else ""))
    turn = {
        "on": bool(c1 and c2 and c3),
        "checks": [
            {"id": "1", "on": c1, "text": f"同步度近 {R['turn_lookback']} 日曾 ≥ {R['turn_peak_n']}/4（最高 {peak}/4），之後連續 {R['turn_days']} 日 ≤ {R['turn_low_n']}/4（目前連續 {low_streak} 日）"},
            {"id": "2", "on": c2, "text": "信用由上往下收斂：CCC 收斂中，B／BB／BBB 都沒有在擴大"},
            {"id": "3", "on": c3, "text": f"MMF 連續 {R['mmf_weeks']} 週流出、以機構型為主（{mmf_txt}）"},
        ],
    }

    return {
        "date": today["d"], "n": today["n"], "total": len(DOMAINS),
        "light": light, "light_name": LIGHT_NAME[light], "streak_ge2": s_y,
        "domains": [{"id": k, "name": n, "desc": ds, "on": today["flags"].get(k), "why": today["why"].get(k) or [],
                     "since": starts.get(k), "asof": today["asof"].get(k), "missing": today["missing"].get(k) or []}
                    for k, n, ds in DOMAINS],
        "contagion": contagion,
        "timeline": {"dates": [x["d"] for x in show], "segs": timeline,
                     "n": [x["n"] for x in show]},
        "sentiment": {"vix": vix_v, "fg": fg_v, "panic": panic, "greed": greed},
        "quadrant": {"key": quad[0], "name": quad[1], "text": quad[2]},
        "turn": turn,
        "rules": R,
    }


def _tax_or_qend_week(dstr):
    """MMF 週資料的季節性流出：4 月繳稅季（4/8–4/22）、季底前後（月 3/6/9/12 的 25 日後與次月 5 日前）"""
    d = date.fromisoformat(dstr)
    if d.month == 4 and 8 <= d.day <= 22:
        return True
    if d.month in (3, 6, 9, 12) and d.day >= 25:
        return True
    return d.month in (1, 4, 7, 10) and d.day <= 5


def weekly_table(sync, week_dates):
    """週報用：本週每天每個領域的狀態"""
    by = {d: i for i, d in enumerate(sync["timeline"]["dates"])}
    rows = []
    for k, n, _ in DOMAINS:
        segs = sync["timeline"]["segs"].get(k) or []
        cells = []
        for d in week_dates:
            on = any(a <= d <= b for a, b in segs) if d in by else None
            cells.append(on)
        rows.append({"id": k, "name": n, "cells": cells, "days_on": sum(1 for c in cells if c)})
    return {"dates": week_dates, "rows": rows,
            "n": [sync["timeline"]["n"][by[d]] if d in by else None for d in week_dates]}
