"""
2027 Q1 推演 checkpoint —— 依報告〈2026 年底至 2027Q1 Fed 重啟 RMP 與宏觀操作推演〉自動判定目前走到哪個方向

三組 checkpoint（門檻都在 Q1_RULES，改數字即可）：
  1. 殖利率曲線：熊陡／熊平 → 全線急彈 → 牛陡
  2. HY OAS × 2Y：階段 A（禁止接刀）→ B（左側極限買點）→ C（右側確認買點）
  3. 資金切分：第一階段（按兵不動）→ 第二階段（主戰場）→ 第三階段（右側收尾）

輸入都是 [[日期, 數值], ...] 依日期排序；殖利率單位 %，準備金百萬美元。
純函式、不連網，方便測試（tests/test_q1_checkpoints.py）。
"""

Q1_RULES = {
    # 1. 殖利率曲線
    "curve_win": 10,            # 用近 10 個交易日（約 2 週）的變動判斷形態
    "curve_min_bp": 5,          # 變動小於 5bp 視為沒方向
    "curve_spike_bp": 25,       # 全線急彈：2Y 與 10Y 都在 10 日內上升 ≥ 25bp
    "bull_week_bp": 20,         # 牛陡確認：2Y 單週（5 日）下跌 ≥ 20bp 且低於政策利率下限
    # 共用壓力門檻
    "reserves_floor": 2_800_000,  # 銀行準備金警戒線（百萬美元）＝ 2.8 兆
    "hy_alert": 4.0,            # HY OAS 警戒線（%）
    "hy_panic": 5.0,            # HY OAS 恐慌尖峰（%）
    # 2. HY × 2Y
    "hy_rise_win": 20,          # 「向上擴大」＝ 較 20 個交易日前上升
    "c_hy_peak_min": 4.5,       # 階段 C：近 60 日 HY 高點至少到過 4.5%
    "c_hy_retrace": 0.5,        #         且已從高點回落 ≥ 0.5 個百分點
    "c_y2_stable_bp": 10,       #         2Y 近 5 日變動在 ±10bp 內（趨穩）
    "c_move_retrace": 0.10,     # 輔助：MOVE 較 60 日高點回落 ≥ 10%
    "c_bill_retrace_bp": 10,    # 輔助：3M T-bill 較 60 日高點回落 ≥ 10bp
    "peak_win": 60,
    # 3. 資金切分
    "tga_peak": 1_000_000,      # TGA ≥ 1 兆（百萬美元）視為抽水高峰
}

CURVE_STAGES = [[1, "熊陡／熊平"], [2, "全線急彈"], [3, "牛陡"]]
CREDIT_STAGES = [[0, "未啟動"], [1, "A 禁止接刀"], [2, "B 左側極限"], [3, "C 右側確認"]]
FUND_STAGES = [[1, "第一階段"], [2, "第二階段"], [3, "第三階段"]]

# 報告裡各階段的操作（顯示用）
FUND_ACTION = {
    1: {"window": "報告時間表：2027 年 1 月上旬～1 月下旬",
        "white": "只接回踩週 40／48／52 MA 的白隊標的，每週最多 1 筆；SCTR > 75 不追",
        "blue": "按兵不動，最多第 1 階（20%）；僅核心瓶頸砸到日線 200MA 且黃金／BTC 未再破底時輕倉試探",
        "bil": "維持 80%–100% 藍隊預備金 ＋ 100% 白隊血條在 BIL"},
    2: {"window": "報告時間表：2027 年 2 月～3 月中旬（主戰場）",
        "white": "若被砸穿週 52 MA，用白隊預留現金把防守底倉建滿並鎖死",
        "blue": "主梯次：砸至日線 240MA 投入 25%；HY 衝高＋2Y 跌破政策利率下限＋砸穿 365MA 放量恐慌，投入 30%",
        "bil": "藍隊預備金逐步降至 25%（鎖死的真子彈）；白隊 10%–15% 血條不動"},
    3: {"window": "報告時間表：2027 年 3 月底～Q2 初",
        "white": "停止買進、收租領息；白隊市值超過總資產 60% 時切出超額浮盈回補 BIL",
        "blue": "評估最後 25% 真子彈：若跌破 365MA 逾 20%，待 HY 收斂＋日線 MACD 底背離後分批打入",
        "bil": "恢復白隊 10%–15% 總資產的永久 BIL 防空洞"},
}
CREDIT_ACTION = {
    0: "HY 尚未突破警戒線，不屬於這組買點訊號",
    1: "不是買點：藍隊不重倉接刀，資金守在 T-Bills",
    2: "左側深坑買點（藍隊第 3 階 30%）：需配合藍隊標的砸穿日線 365MA、黃金／BTC 止跌",
    3: "右側確認買點：可動用最後預留的進攻子彈或右側加碼",
}
CURVE_MEANING = {
    "熊陡": "長端漲得比短端多：市場在定價長債供給（縮表）；對高估值成長股殺傷最大",
    "熊平": "短端漲得比長端多：在定價升息與經濟轉弱",
    "熊平倒掛": "10Y−2Y 跌破零軸：市場開始交易銀行利差惡化與經濟停滯",
    "全線急彈": "長短端同步急拉＋準備金／信用壓力：流動性斷層測試點，長債不避險、股債雙殺",
    "牛陡": "2Y 跳水、10Y 回落較慢：市場被迫定價停止縮表與緊急降息",
    "牛平": "長端跌得比短端多：避險買長債",
    "平行上移": "長短端同步上升，曲線形狀沒變",
    "平行下移": "長短端同步下跌，曲線形狀沒變",
    "盤整": "近兩週長短端都沒有明顯方向",
}


def _v(s, back=0):
    """倒數第 back 筆的值（0＝最新）；不夠長回傳 None"""
    return s[-1 - back][1] if s and len(s) > back else None


def _chg_bp(s, n):
    a, b = _v(s), _v(s, n)
    return None if a is None or b is None else round((a - b) * 100, 1)


def _max_recent(s, n):
    return max(v for _, v in s[-n:]) if s else None


def _align(a, b):
    """兩條序列取共同日期"""
    m = dict(b)
    return [[d, v, m[d]] for d, v in a if d in m]


def curve_checkpoint(y2, y10, floor, reserves, hy, R=Q1_RULES):
    j = _align(y2, y10)
    if len(j) <= R["curve_win"]:
        return {"stage": None, "shape": "資料不足", "checks": [], "meaning": ""}
    w = R["curve_win"]
    d2 = round((j[-1][1] - j[-1 - w][1]) * 100, 1)
    d10 = round((j[-1][2] - j[-1 - w][2]) * 100, 1)
    ds = round(d10 - d2, 1)
    level = (d2 + d10) / 2
    spread = round(j[-1][2] - j[-1][1], 2)
    y2_now = j[-1][1]
    d2_5 = round((j[-1][1] - j[-6][1]) * 100, 1) if len(j) > 5 else None
    mn = R["curve_min_bp"]

    res_now = _v(reserves)
    hy_now = _v(hy)
    hy_up = _chg_bp(hy, R["hy_rise_win"])
    stress_res = None if res_now is None else res_now < R["reserves_floor"]
    stress_hy = None if hy_now is None else (hy_now >= R["hy_alert"] and (hy_up or 0) > 0)
    stress = bool(stress_res) or bool(stress_hy)
    spike = d2 >= R["curve_spike_bp"] and d10 >= R["curve_spike_bp"]

    if spike and stress:
        shape = "全線急彈"
    elif abs(ds) < mn and abs(level) < mn:
        shape = "盤整"
    elif abs(ds) < mn:
        shape = "平行上移" if level > 0 else "平行下移"
    elif level >= 0:
        shape = "熊陡" if ds > 0 else ("熊平倒掛" if spread < 0 else "熊平")
    else:
        shape = "牛陡" if ds > 0 else "牛平"

    bull_confirm = (shape == "牛陡" and floor is not None and y2_now < floor
                    and d2_5 is not None and d2_5 <= -R["bull_week_bp"])
    if shape == "全線急彈":
        stage = 2
    elif bull_confirm:
        stage = 3
    else:
        stage = 1   # 熊陡／熊平拉鋸（或尚未出現第二、三階段的條件）

    if stage == 2:
        label = "全線急彈：第二階段"
    elif stage == 3:
        label = "牛陡確認：第三階段"
    elif shape in ("熊陡", "熊平", "熊平倒掛"):
        label = f"{shape}：第一階段拉鋸"
    elif shape == "牛陡":
        label = "牛陡初現：2Y 仍在政策利率下限之上，尚未確認第三階段" if floor is None or y2_now >= floor \
            else "牛陡：2Y 已低於下限，但單週跌幅還不夠大"
    else:
        label = f"{shape}：不屬於推演中的形態"

    checks = [
        {"id": "形態", "on": shape in ("熊陡", "熊平", "熊平倒掛"),
         "text": f"第一階段：熊陡或熊平（目前 {shape}；10 日 2Y {d2:+.0f}bp、10Y {d10:+.0f}bp、利差 {ds:+.0f}bp）"},
        {"id": "急彈", "on": spike,
         "text": f"第二階段：2Y 與 10Y 都 10 日上升 ≥ {R['curve_spike_bp']}bp"},
        {"id": "壓力", "on": None if stress_res is None and stress_hy is None else stress,
         "text": f"　＋準備金 < {R['reserves_floor'] / 1e6:.1f} 兆，或 HY ≥ {R['hy_alert']:.1f}% 且擴大"},
        {"id": "牛陡", "on": shape == "牛陡",
         "text": "第三階段：2Y 跌得比 10Y 多、利差拉開（牛陡）"},
        {"id": "破底", "on": None if floor is None or d2_5 is None else (y2_now < floor and d2_5 <= -R["bull_week_bp"]),
         "text": f"　＋2Y 低於政策利率下限{'' if floor is None else f' {floor:.2f}%'}，且單週跌 ≥ {R['bull_week_bp']}bp"
                 + ("" if d2_5 is None else f"（5 日 {d2_5:+.0f}bp）")},
    ]
    return {
        "stage": stage, "shape": shape, "label": label, "meaning": CURVE_MEANING.get(shape, ""),
        "nums": {"y2": y2_now, "y10": j[-1][2], "spread": spread, "d2_10d": d2, "d10_10d": d10,
                 "dspread_10d": ds, "d2_5d": d2_5, "floor": floor, "date": j[-1][0]},
        "checks": checks,
        "spark_spread": [[d, round(b - a, 3)] for d, a, b in j[-130:]],
    }


def credit_checkpoint(hy, y2, floor, move, bill3m, R=Q1_RULES):
    hy_now, y2_now = _v(hy), _v(y2)
    if hy_now is None or y2_now is None or floor is None:
        return {"stage": None, "name": "資料不足", "checks": [], "action": ""}
    hy_up = _chg_bp(hy, R["hy_rise_win"])
    d2_5 = _chg_bp(y2, 5)
    hy_peak = _max_recent(hy, R["peak_win"])
    above = hy_now >= R["hy_alert"]
    below_floor = y2_now < floor

    c_core = (hy_peak >= R["c_hy_peak_min"] and hy_now <= hy_peak - R["c_hy_retrace"]
              and below_floor and d2_5 is not None and abs(d2_5) <= R["c_y2_stable_bp"])
    mv_peak = _max_recent(move, R["peak_win"])
    move_down = None if not move else _v(move) <= mv_peak * (1 - R["c_move_retrace"])
    bl_peak = _max_recent(bill3m, R["peak_win"])
    bill_down = None if not bill3m else (bl_peak - _v(bill3m)) * 100 >= R["c_bill_retrace_bp"]
    b_core = above and below_floor and d2_5 is not None and d2_5 <= -R["bull_week_bp"]

    if c_core:
        stage = 3
    elif b_core:
        stage = 2
    elif above and (hy_up or 0) > 0 and not below_floor:
        stage = 1
    elif above:
        stage = 1   # 已過警戒線但方向不明，仍以「禁止接刀」處理
    else:
        stage = 0

    checks = [
        {"id": "A", "on": above and not below_floor,
         "text": f"HY ≥ {R['hy_alert']:.1f}%（目前 {hy_now:.2f}%，20 日 {0 if hy_up is None else hy_up:+.0f}bp）且 2Y 守在政策利率下限 {floor:.2f}% 之上（目前 {y2_now:.2f}%）"},
        {"id": "B", "on": b_core,
         "text": f"HY ≥ {R['hy_alert']:.1f}% 且 2Y 單週跌 ≥ {R['bull_week_bp']}bp、跌破 {floor:.2f}%"
                 + ("" if d2_5 is None else f"（5 日 {d2_5:+.0f}bp）")},
        {"id": "B+", "on": hy_now >= R["hy_panic"],
         "text": f"　HY 衝到 {R['hy_panic']:.0f}% 以上恐慌尖峰"},
        {"id": "C", "on": c_core,
         "text": f"HY 近 {R['peak_win']} 日高點 ≥ {R['c_hy_peak_min']}%（{hy_peak:.2f}%）後回落 ≥ {R['c_hy_retrace']}，2Y 低於下限且趨穩"},
        {"id": "C1", "on": move_down,
         "text": f"　輔助：MOVE 較 {R['peak_win']} 日高點回落 ≥ {R['c_move_retrace'] * 100:.0f}%"},
        {"id": "C2", "on": bill_down,
         "text": f"　輔助：3M T-bill 較 {R['peak_win']} 日高點回落 ≥ {R['c_bill_retrace_bp']}bp"},
    ]
    return {
        "stage": stage, "name": dict(CREDIT_STAGES)[stage], "action": CREDIT_ACTION[stage],
        "c_support": sum(1 for x in (move_down, bill_down) if x),
        "nums": {"hy": hy_now, "hy_20d_bp": hy_up, "hy_peak60": hy_peak, "y2": y2_now, "floor": floor,
                 "y2_5d_bp": d2_5, "move": _v(move), "bill3m": _v(bill3m)},
        "checks": checks,
    }


def funding_checkpoint(curve, credit, reserves, hy, tga, debt_ceiling, R=Q1_RULES):
    """debt_ceiling：手動狀態，"未觸及"／"談判中"／"已解決"（其他值當成未知）"""
    res_now, hy_now, tga_now = _v(reserves), _v(hy), _v(tga)
    dc = debt_ceiling if debt_ceiling in ("未觸及", "談判中", "已解決") else None
    s2 = {
        "res": None if res_now is None else res_now < R["reserves_floor"],
        "hy": None if hy_now is None else hy_now >= R["hy_alert"],
        "dc": None if dc is None else dc == "談判中",
        "curve": None if curve.get("stage") is None else curve["stage"] == 2,
    }
    s3 = {
        "credit_c": None if credit.get("stage") is None else credit["stage"] == 3,
        "dc_done": None if dc is None else dc != "談判中",
    }
    if s3["credit_c"] and s3["dc_done"] is not False:
        stage = 3
    elif any(v for v in s2.values()):
        stage = 2
    else:
        stage = 1
    checks = [
        {"id": "1", "on": None if tga_now is None else tga_now >= R["tga_peak"],
         "text": "第一階段背景：TGA 衝向 1 兆抽水高峰"
                 + ("" if tga_now is None else f"（目前 {tga_now / 1e6:.3f} 兆）")},
        {"id": "2a", "on": s2["res"],
         "text": f"第二階段：銀行準備金跌破 {R['reserves_floor'] / 1e6:.1f} 兆"
                 + ("" if res_now is None else f"（目前 {res_now / 1e6:.3f} 兆）")},
        {"id": "2b", "on": s2["hy"],
         "text": f"第二階段：HY OAS ≥ {R['hy_alert']:.1f}%" + ("" if hy_now is None else f"（目前 {hy_now:.2f}%）")},
        {"id": "2c", "on": s2["dc"], "text": f"第二階段：債務上限談判中（手動：{debt_ceiling or '未填'}）"},
        {"id": "2d", "on": s2["curve"], "text": "第二階段：殖利率曲線全線急彈"},
        {"id": "3a", "on": s3["credit_c"], "text": "第三階段：HY × 2Y 走到階段 C"},
        {"id": "3b", "on": s3["dc_done"], "text": "第三階段：債務上限已解決或未觸及"},
    ]
    return {"stage": stage, "name": dict(FUND_STAGES)[stage], **FUND_ACTION[stage], "checks": checks}


def evaluate_q1(y2, y10, floor_series, hy, reserves, move, bill3m, tga, manual, R=Q1_RULES):
    floor = _v(floor_series)
    q = manual or {}
    curve = curve_checkpoint(y2, y10, floor, reserves, hy, R)
    credit = credit_checkpoint(hy, y2, floor, move, bill3m, R)
    fund = funding_checkpoint(curve, credit, reserves, hy, tga, q.get("debt_ceiling"), R)
    return {
        "curve": curve, "credit": credit, "funding": fund,
        "walsh_plan": q.get("walsh_plan") or "",
        "debt_ceiling": q.get("debt_ceiling") or "",
        "note": q.get("note") or "",
        "stages": {"curve": CURVE_STAGES, "credit": CREDIT_STAGES, "funding": FUND_STAGES},
        "rules": R,
    }
